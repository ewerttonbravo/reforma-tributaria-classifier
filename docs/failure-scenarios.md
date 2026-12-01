# Failure scenarios

How to reproduce each failure scenario by hand, and how to break the protection that handles it. This document grows with tasks 10 to 15 of the [roadmap](roadmap.md).

Every section assumes Kafka and PostgreSQL running (`docker compose up -d`), the official calculator on `:8080` and the service built (`./mvnw -DskipTests package`), as in [running](running.md).

## Crash before publishing (task 10)

The service commits a product's offset only after its result is sent (D20). A product in flight when the service dies is classified again when it comes back.

### Reproduce
0. Start from an empty broker, so the topics and the group's offsets hold this run only: `docker compose down && docker compose up -d` (the broker has no volume, so this deletes every topic).
1. Start the service with a Claude API key and no other arguments: `java -jar target/tax-classifier.jar`.
2. In another terminal, publish the sample: `java -jar target/tax-classifier.jar publish samples/products.csv`.
3. A few seconds later, before the 11 products are done (each one waits on the AI), kill the service without a shutdown: `kill -9 $(pgrep -f 'tax-classifier.jar$')`.
4. Compare what the group committed with what it published:
   ```sh
   docker compose exec kafka /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server localhost:9092 \
     --describe --group tax-classifier
   for topic in produtos-classificados produtos-revisao; do
     docker compose exec kafka /opt/kafka/bin/kafka-get-offsets.sh --bootstrap-server localhost:9092 --topic $topic
   done
   ```
   The sum of `CURRENT-OFFSET` over the partitions of `produtos` is the number of products committed; the offsets of the two output topics add up to the results published. Committed is never above published: no product was committed without its result. A product whose classification failed counts as published too, since it goes to review before its offset is committed (D25); the only exception is a product logged as `Gave up sending to review`, committed with no result (trade-off "Review send failure"). `LAG` above 0 shows products still to classify, read or not.
5. Start the service again. The broker keeps the dead consumer in the group until its session times out (`session.timeout.ms`), so the new one may sit idle before it gets the partitions. Compare only once it is done or stopped: the commands of step 4 run seconds apart, so while the service consumes they read different moments. Once it is done, `LAG` is 0 on every partition and every product of the sample is on `produtos-classificados` or `produtos-revisao` (see [running](running.md#classify-products)).

### Break it
Turn on the client's auto-commit and run the crash test, which throws an `Error` before publishing, as a fatal error such as `OutOfMemoryError` would:

```sh
./mvnw -Dtest=ClassificationListenerTest#productIsClassifiedAgainWhenTheServiceDiesBeforePublishing \
  -Dspring.kafka.consumer.enable-auto-commit=true test
```

It fails with `no record with key P009 in produtos-classificados`: the consumer that stopped committed its position on close, past the product it never published, so the product is lost. Without the flag the test passes.

### What it does not cover
A death between the send and the commit publishes the result twice (trade-off "At-least-once"); the AI is still paid once, as the next section shows.

## Duplicate message (task 11b)

The service saves the AI's suggestion per product code, description and NCM as soon as the AI answers (D21, D22). A product read again is checked against the official list of the day, calculated on its own price and published again, without a new call to the AI.

### Reproduce
0. Start from an empty broker and database: `docker compose down && docker compose up -d` (neither has a volume).
1. Start the service with a Claude API key: `java -jar target/tax-classifier.jar`.
2. Publish the sample: `java -jar target/tax-classifier.jar publish samples/products.csv`. Its 11 lines hold 10 products: P001 comes twice, at two prices.
3. Once `LAG` is 0 (step 4 of the previous section), count the saved suggestions:
   ```sh
   docker compose exec postgres psql -U tax_classifier -c 'select count(*), max(created_at) from ai_suggestions'
   ```
   The count is 10: the second P001 reused the first one's suggestion, and both of its results carry that suggestion, at 25.90 and 26.50.
4. Publish the same file again and wait for `LAG` 0. The output topics hold 11 more results, and the query of step 3 shows the same count and the same `max(created_at)`: no product was sent to the AI again.

### Break it
Delete the saved suggestions and publish again:

```sh
docker compose exec postgres psql -U tax_classifier -c 'truncate ai_suggestions'
java -jar target/tax-classifier.jar publish samples/products.csv
```

Once `LAG` is 0, the query of step 3 shows 10 rows with a newer `max(created_at)`: every product was paid for again.

### What it does not cover
Two instances classifying the same product at once both pay for the AI, and both publish the first answer saved (D21, D22; task 15 runs two instances). A description saved once precomposed and once decomposed is two products to the store (D21).

## Calculator down and back (task 12b)

A calculator that does not answer, refuses the connection or answers 5xx fails as `CalculatorUnavailable` (D23), and the listener retries the product in place, with waits of 1, 2, 4, 8, 16 and 30 s (D24). The products behind it on the consumer's partitions wait too, so their order holds. A calculator back within that minute classifies the product, and the AI is not paid again, since its suggestion was saved before the calculation (D22).

### Reproduce
The calculator is stopped once the official lists are read, so the products reach the AI and fail at the calculation, after their suggestions are saved.

0. Start from an empty broker and database: `docker compose down && docker compose up -d`, with the calculator running.
1. Start the service with a Claude API key: `java -jar target/tax-classifier.jar`.
2. Publish one product and wait for it on `produtos-classificados`: the service has read and cached the day's official lists (D16).
   ```sh
   printf 'code;description;ncm;price\nP100;Arroz tipo 1 5kg;10063021;25.90\n' > /tmp/one.csv
   java -jar target/tax-classifier.jar publish /tmp/one.csv
   ```
3. Stop the calculator (Ctrl-C in its terminal) and publish the sample: `java -jar target/tax-classifier.jar publish samples/products.csv`. Each product is sent to the AI, its suggestion saved, and its calculation fails and is retried; the log shows `Record in retry and not yet recovered` at each attempt.
4. Within 20 s, start the calculator again (see [running](running.md#run-the-official-calculator)); it took 19 to 26 s to start. Once it answers, the waiting products are classified.
5. Once `LAG` is 0 (step 4 of the first section), every product of the sample is on `produtos-classificados` or `produtos-revisao`, and the count of saved suggestions (step 3 of the previous section) is 11, P100 and the sample's 10: the retries did not pay for the AI again. Run by hand: the calculator answered 26 s after it was started, and the 12 results, 9 classified and 3 for review, were all out 56 s after that, the remaining products still waiting on the AI.

### Break it
Turn the retries off and repeat with the calculator stopped:

```sh
java -jar target/tax-classifier.jar --classification.retry.max-retries=0
```

Each product is tried once and sent to `produtos-revisao` as `FAILED`, with the `CalculatorUnavailable` that caused it (next section), instead of waiting for the calculator: run by hand, it reached review 0.7 s after it was published. The same happens with the retries on when the calculator stays down for more than a minute: run by hand, a product was tried 7 times, 1, 2, 4, 8, 16 and 30 s apart, and reached review 62 s after it was published; the next one gets a fresh minute.

### What it does not cover
A product whose retries ran out goes to review, not back to the calculator once it returns: someone has to publish it again. A failure of PostgreSQL or of the send is not retried (trade-off "Database and send without retry").

## Permanent failure (task 13)

A product whose classification fails for good, such as a refusal of the AI or a 4xx from the calculator, or whose retries ran out, goes to `produtos-revisao` with `reason` `FAILED` and the failure's message as `cause`, and only then is its offset committed (D25). A record on `produtos` that is not a product's JSON goes there too, with `product: null`, and a product missing a field goes with the field named. No product is left without a result.

### Reproduce
The calculator stays stopped from the start, so the product fails at the official list, before the AI is asked.

0. Start from an empty broker and database, `docker compose down && docker compose up -d`, with the calculator stopped.
1. Start the service with a Claude API key: `java -jar target/tax-classifier.jar`.
2. Publish one product and read the review topic:
   ```sh
   printf 'code;description;ncm;price\nP200;Arroz tipo 1 5kg;10063021;25.90\n' > /tmp/one.csv
   java -jar target/tax-classifier.jar publish /tmp/one.csv
   docker compose exec kafka /opt/kafka/bin/kafka-console-consumer.sh --bootstrap-server localhost:9092 \
     --topic produtos-revisao --from-beginning --property print.key=true
   ```
   Run by hand, P200 reached review 62 s after it was published, once its retries ran out (previous section):
   ```
   P200	{"product":{"code":"P200","description":"Arroz tipo 1 5kg","ncm":"10063021","price":"25.90"},"suggestion":null,"reason":"FAILED","errors":[],"cause":"the calculator is unavailable: I/O error on GET request for \"http://localhost:8080/api/calculadora/dados-abertos/situacoes-tributarias/cbs-ibs\": null"}
   ```
3. Send a record that is not JSON and a product without its NCM straight to `produtos`:
   ```sh
   printf 'P201:oops\nP202:{"code":"P202","description":"Feijão carioca 1kg","price":"8.49"}\n' |
     docker compose exec -T kafka /opt/kafka/bin/kafka-console-producer.sh --bootstrap-server localhost:9092 \
       --topic produtos --property parse.key=true --property key.separator=:
   ```
   Both reach review at once, with no retry:
   ```
   P201	{"product":null,"suggestion":null,"reason":"FAILED","errors":[],"cause":"failed to deserialize"}
   P202	{"product":{"code":"P202","description":"Feijão carioca 1kg","ncm":null,"price":"8.49"},"suggestion":null,"reason":"FAILED","errors":[],"cause":"the product has no ncm"}
   ```
4. `LAG` is 0 on every partition (step 4 of the first section): the three records were committed after their reviews were sent.

### Break it
Put back the error handler's default recoverer, which logs a failed record and skips it, in `ClassificationConfiguration`:

```java
var handler = new DefaultErrorHandler(backOff);
```

and run `./mvnw -Dtest=ClassificationListenerTest#permanentFailureGoesToReviewWithItsCause test`. It fails with `no record with key P003 in produtos-revisao`: the refused product was committed with no result.

### What it does not cover
A failed send to `produtos-revisao` classifies the record again, up to 3 times, then logs it at ERROR and skips it (trade-off "Review send failure"); with one broker, this cannot be caused by hand without stopping the consumer too, so `ReviewRecovererTest` covers it. A malformed record's review carries neither its value nor its offset (trade-off "Malformed record in review"). A result whose own send failed reaches review as `FAILED`, without its suggestion (D25).

## Updates of the same product (task 14)

Every update of a product is published under its code, so it lands on the same partition of `produtos` (D7). The listener reads a partition in order and retries a failed record in place, so a later update waits behind one that is retried instead of overtaking it (D24). Its results go out under the same key, so they keep that order on the output topic (D15).

### Reproduce
The first update finds the calculator stopped; the second is published once the calculator is back, while the first still waits for its next attempt. The waits are raised to 90 s, well past the time the calculator takes to start (D24), so there is time to publish the second while the first waits.

0. Start from an empty broker and database: `docker compose down && docker compose up -d`, with the calculator running.
1. Start the service with a Claude API key and waits of 90 s:
   ```sh
   java -jar target/tax-classifier.jar --classification.retry.initial-interval=90s \
     --classification.retry.max-interval=90s --classification.retry.max-retries=3
   ```
2. Publish one product and wait for it on `produtos-classificados`, so the day's official lists are cached (D16), as in step 2 of "Calculator down and back".
3. Stop the calculator and publish the first update:
   ```sh
   printf 'code;description;ncm;price\nP300;Arroz tipo 1 5kg;10063021;25.90\n' > /tmp/first.csv
   java -jar target/tax-classifier.jar publish /tmp/first.csv
   ```
   Once its suggestion is saved its calculation fails, and the log shows `Record in retry and not yet recovered`:
   ```sh
   docker compose exec postgres psql -U tax_classifier -c "select count(*) from ai_suggestions where product_code = 'P300'"
   ```
4. Start the calculator again (see [running](running.md#run-the-official-calculator)). Once it answers, check that P300 has no result yet on `produtos-classificados` (step 5) and publish the second update:
   ```sh
   printf 'code;description;ncm;price\nP300;Arroz tipo 1 5kg;10063021;26.50\n' > /tmp/second.csv
   java -jar target/tax-classifier.jar publish /tmp/second.csv
   ```
5. Read the product's results:
   ```sh
   docker compose exec kafka /opt/kafka/bin/kafka-console-consumer.sh --bootstrap-server localhost:9092 \
     --topic produtos-classificados --from-beginning --formatter-property print.key=true \
     --formatter-property print.partition=true --formatter-property print.timestamp=true
   ```
   Both P300 results are on the same partition, 25.90 before 26.50. Run by hand: the second update was published 34 s after the calculator answered and waited 37 s behind the first; both came out at the first's next attempt, 52 ms apart, in order.

### Break it
Turn the retry non-blocking with Spring Boot's switch to retry topics, and run the ordering test:

```sh
./mvnw -Dtest=ClassificationListenerTest#updatesOfTheSameProductAreClassifiedInOrder \
  -Dspring.kafka.retry.topic.enabled=true test
```

It fails with the results as `["2.00", "1.00"]`: the first update was moved to `produtos-retry` to wait, and the second, which found the calculator up, was classified before it. Without the flag the test passes.

By hand, repeat steps 0 to 5 with the service of step 1 started instead with retry topics that wait 90 s:

```sh
java -jar target/tax-classifier.jar --spring.kafka.retry.topic.enabled=true \
  --spring.kafka.retry.topic.attempts=3 --spring.kafka.retry.topic.backoff.delay=90s \
  --spring.kafka.retry.topic.backoff.max-delay=90s
```

The topics `produtos-retry` and `produtos-dlt` appear. In step 3 the log line does not show up: the first update waits on `produtos-retry` instead, so wait for it there (step 5 with `--topic produtos-retry`) before starting the calculator. Run by hand: the second update, published 34 s after the calculator answered, came out 6.6 s later, and the first came out 30 s after it, 90 s after it entered `produtos-retry`: 26.50 before 25.90. Without `max-delay` the wait stays at its default ceiling of 30 s whatever the `delay`: run by hand, the first update came back after 31 s, before the second could be published, and the order held by chance.

### What it does not cover
A product's results keep their order within each output topic, but not across them: an update sent to `produtos-revisao` and the next one classified on `produtos-classificados` carry nothing that orders them (trade-off "Order across output topics"). A death between a result's send and its commit publishes that result again before the next update's (trade-off "At-least-once"). Two instances of the service are the next section.

## Rebalance with two instances (task 15)

Two instances of the service share the consumer group `tax-classifier`, so Kafka splits the 3 partitions of `produtos` between them. Each commits a product's offset only after its result is sent (D20) and saves the AI's answer in the PostgreSQL both share (D21, D22). When one dies, the other takes its partitions from their committed offsets: a product the dead one had not published is classified by the survivor, one it had published is not read again, and the AI is not paid again for one it had asked.

### Reproduce
0. Start from an empty broker and database: `docker compose down && docker compose up -d`, with the calculator running.
1. Start two instances at the same time, each in its own terminal, with a Claude API key and a client id that tells them apart:
   ```sh
   java -jar target/tax-classifier.jar --spring.kafka.consumer.client-id=a
   java -jar target/tax-classifier.jar --spring.kafka.consumer.client-id=b
   ```
2. Once both logs show `partitions assigned`, list the group's members:
   ```sh
   docker compose exec kafka /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server localhost:9092 \
     --describe --group tax-classifier --members --verbose
   ```
   Two members, `a-0` and `b-0`, one holding two partitions and the other one.
3. Publish the sample, `java -jar target/tax-classifier.jar publish samples/products.csv`, and while it is classified kill the instance holding two partitions without a shutdown: `kill -9 <its pid>` (`pgrep -fl tax-classifier.jar` shows each one's `client-id`).
4. The survivor gets the dead one's partitions only once the broker drops it from the group, after `session.timeout.ms` (45 s by default): its log shows `partitions assigned: [produtos-0, produtos-1, produtos-2]`.
5. Once `LAG` is 0 (step 4 of the first section), count the results per product on both output topics, and the saved suggestions (step 3 of "Duplicate message"):
   ```sh
   for topic in produtos-classificados produtos-revisao; do
     docker compose exec kafka /opt/kafka/bin/kafka-console-consumer.sh --bootstrap-server localhost:9092 \
       --topic $topic --from-beginning --timeout-ms 30000 --formatter-property print.key=true
   done | cut -f1 | sort | uniq -c
   ```
   11 results, P001 twice (at 25.90 and 26.50, as in the sample) and every other product once, and 10 saved suggestions. Run by hand: `a` held partitions 0 and 1 and was killed with 8 of the 11 results out; `b` took the three partitions 43 s later and classified the rest, with no product missing, none twice and the AI paid once per product.

### Break it
The test runs a second instance next to the test's own and kills the owner of partition 0 with an `Error` after the AI answered P021 and before it is published, behind P020, already published, and ahead of P022. Turn on the client's auto-commit:

```sh
./mvnw -Dtest=ClassificationListenerTest#nothingIsLostNorDuplicatedWhenAnInstanceDies \
  -Dspring.kafka.consumer.enable-auto-commit=true test
```

It fails with `[P021] expected: 1L but was: 0L`: closing the dead consumer committed its position past P021, so the survivor started after it and the product was lost. Without the flag the test passes.

To see a duplicate, repeat steps 0 to 5 with both instances committing on a timer instead of after each product, and kill the instance within a minute of its `partitions assigned` line:

```sh
java -jar target/tax-classifier.jar --spring.kafka.consumer.client-id=a \
  --spring.kafka.listener.ack-mode=time --spring.kafka.listener.ack-time=1m
```

and `b` alike. Run by hand: `a`'s partitions held 8 of the sample's 11 records, and `a` had published 6 of them when it was killed, with nothing of its partitions committed; `b` read the 8 again: 17 results, the 6 that `a` had published twice. The saved suggestions stayed at 10, so the duplicates did not pay for the AI again (D22). The test cannot show this one: the `Error` skips the commit of pending acknowledgements, but closing the consumer revokes its partitions, and Spring Kafka commits them there (D20); a `kill -9` runs no revoke. The build still catches the switch: `listenerCommitsEachProductOnItsOwn` fails with `expected: RECORD but was: TIME` under `-Dspring.kafka.listener.ack-mode=time`.

### What it does not cover
A death between a result's send and its commit publishes that result again (trade-off "At-least-once"). An instance that loses the group without dying, paused past `session.timeout.ms` or `max.poll.interval.ms`, may still be classifying a product when the other takes it: both pay for the AI and publish the first answer saved (D21, D22); this was not reproduced. The dead instance's products wait for the session timeout before the survivor takes them (43 s by hand). Two instances started together on an empty database both started, in both runs by hand: the `CREATE TABLE IF NOT EXISTS` of `schema.sql` was not seen to fail when run at once.
