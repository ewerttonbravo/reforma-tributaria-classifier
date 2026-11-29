#!/usr/bin/env bash
# Classifies samples/products.csv end to end and prints the results.
# Needs `docker compose up -d`, the official calculator and ANTHROPIC_API_KEY.
set -euo pipefail
cd "$(dirname "$0")/.."

CALCULATOR="${CALCULATOR_BASE_URL:-http://localhost:8080/api/calculadora}"
LOG=target/run-sample.log
TIMEOUT_S=300

fail() { echo "run-sample: $*" >&2; exit 1; }
kafka() { docker compose exec -T kafka /opt/kafka/bin/"$@" --bootstrap-server localhost:9092; }

[[ -n "${ANTHROPIC_API_KEY:-}" ]] || fail "ANTHROPIC_API_KEY is not set"
running=$(docker compose ps --status running --services)
for service in kafka postgres; do
  grep -qx "$service" <<<"$running" || fail "$service is not running: docker compose up -d"
done
curl -sf "$CALCULATOR/dados-abertos/versao" | grep -q '"versaoApp":"1.6.1"' \
  || fail "calculator 1.6.1 is not answering at $CALCULATOR"

./mvnw -q -DskipTests package
java -jar target/tax-classifier.jar publish samples/products.csv

java -jar target/tax-classifier.jar --calculator.base-url="$CALCULATOR" >"$LOG" 2>&1 &
service=$!
# Stops the service on any exit, including a timeout or Ctrl-C.
trap 'kill "$service" 2>/dev/null; wait "$service" 2>/dev/null || true' EXIT
echo "classifying; service log in $LOG"

# Done when the group has committed every record of the 3 partitions of produtos.
deadline=$((SECONDS + TIMEOUT_S))
until kafka kafka-consumer-groups.sh --describe --group tax-classifier 2>/dev/null \
    | awk '$2 == "produtos" && $6 == "0" { n++ } END { exit n == 3 ? 0 : 1 }'; do
  kill -0 "$service" 2>/dev/null || fail "the service stopped; see $LOG"
  ((SECONDS < deadline)) || fail "not classified within ${TIMEOUT_S}s; see $LOG"
  sleep 2
done
kill "$service"
wait "$service" || true
trap - EXIT

# Reads exactly the records on each topic: the console consumer takes about 12 s to join,
# so a short timeout alone can end the read before the first record.
for topic in produtos-classificados produtos-revisao; do
  count=$(kafka kafka-get-offsets.sh --topic "$topic" | awk -F: '{ n += $3 } END { print n + 0 }')
  echo "== $topic: $count"
  ((count == 0)) || kafka kafka-console-consumer.sh --topic "$topic" --from-beginning \
    --max-messages "$count" --timeout-ms 60000 --formatter-property print.key=true 2>/dev/null
done
