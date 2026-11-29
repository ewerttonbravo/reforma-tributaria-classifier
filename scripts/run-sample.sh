#!/usr/bin/env bash
# Classifies samples/products.csv end to end and prints the results.
# Needs `docker compose up -d`, the official calculator and ANTHROPIC_API_KEY.
set -euo pipefail
cd "$(dirname "$0")/.."

CALCULATOR="${CALCULATOR_BASE_URL:-http://localhost:8080/api/calculadora}"
LOG=target/run-sample.log
TIMEOUT_S=300

fail() { echo "run-sample: $*" >&2; exit 1; }
kafka() {
  local tool=$1
  shift
  docker compose exec -T kafka /opt/kafka/bin/"$tool" "$@" --bootstrap-server localhost:9092
}

[[ -n "${ANTHROPIC_API_KEY:-}" ]] || fail "ANTHROPIC_API_KEY is not set"
running=$(docker compose ps --status running --services)
for service in kafka postgres; do
  grep -qx "$service" <<<"$running" || fail "$service is not running: docker compose up -d"
done
# A container runs before its broker or database accepts connections, as right after `up -d`.
ready() {
  kafka kafka-broker-api-versions.sh >/dev/null 2>&1 &&
    docker compose exec -T postgres pg_isready -q -h localhost
}
deadline=$((SECONDS + 60))
until ready; do
  ((SECONDS < deadline)) || fail "Kafka or PostgreSQL is not ready after 60s"
  sleep 2
done
version=$(curl -sf --connect-timeout 2 --max-time 10 "$CALCULATOR/dados-abertos/versao") || true
[[ $version == *'"versaoApp":"1.6.1"'* ]] || fail "calculator 1.6.1 is not answering at $CALCULATOR"

./mvnw -q -DskipTests package
java -jar target/tax-classifier.jar publish samples/products.csv

java -jar target/tax-classifier.jar --calculator.base-url="$CALCULATOR" >"$LOG" 2>&1 &
service=$!
# Stops the service on any exit, including a timeout or Ctrl-C.
trap 'kill "$service" 2>/dev/null; wait "$service" 2>/dev/null || true' EXIT
echo "classifying; service log in $LOG"

# Done when the group has committed every record of every partition of produtos.
deadline=$((SECONDS + TIMEOUT_S))
until kafka kafka-consumer-groups.sh --describe --group tax-classifier 2>/dev/null \
    | awk '$2 == "produtos" { n++; if ($6 != "0") lag = 1 } END { exit n > 0 && !lag ? 0 : 1 }'; do
  kill -0 "$service" 2>/dev/null || fail "the service stopped; see $LOG"
  ((SECONDS < deadline)) || fail "not classified within ${TIMEOUT_S}s; see $LOG"
  sleep 2
done
kill "$service" 2>/dev/null || true
wait "$service" || true
trap - EXIT

# Reads exactly the records on each topic: the console consumer takes about 12 s to join,
# so a short timeout alone can end the read before the first record.
for topic in produtos-classificados produtos-revisao; do
  count=$(kafka kafka-get-offsets.sh --topic "$topic" | awk -F: '{ n += $3 } END { print n + 0 }')
  echo "== $topic: $count"
  ((count == 0)) || kafka kafka-console-consumer.sh --topic "$topic" --from-beginning \
    --max-messages "$count" --timeout-ms 60000 --formatter-property print.key=true
done
