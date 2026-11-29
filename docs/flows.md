# Flows

The main flows of the classifier, drawn from the code. The decisions behind them are in [design](design.md#decisions), their costs in [trade-offs](trade-offs.md) and how to break each failure by hand in [failure scenarios](failure-scenarios.md).

## Components

Hexagonal, in one Maven module (D1). The adapters on the left drive the use cases; the use cases call ports, which the adapters on the right implement. Every dependency points inward, to `application` and `domain`, and `ArchitectureTest` enforces it.

```mermaid
flowchart LR
  csv[/products CSV/]
  produtos[(produtos)]
  classified[(produtos-classificados)]
  review[(produtos-revisao)]
  calculator[official calculator 1.6.1]
  claude[Claude API<br>claude-haiku-5-5]
  postgres[(PostgreSQL<br>ai_suggestions)]

  subgraph driving[adapter: driving]
    publishCommand[PublishCommand]
    listener[ClassificationListener]
    recoverer[ReviewRecoverer]
  end

  subgraph application[application]
    publishProducts[PublishProducts]
    classifyProduct[ClassifyProduct]
    productPublisher{{ProductPublisher}}
    officialCandidates{{OfficialCandidates}}
    aiAdvisor{{AiAdvisor}}
    suggestionStore{{SuggestionStore}}
    taxCalculator{{TaxCalculator}}
    officialLegalBasis{{OfficialLegalBasis}}
  end

  subgraph domain[domain]
    productCsv[ProductCsv]
    suggestionCheck[SuggestionCheck]
    classification[Classification]
  end

  subgraph driven[adapter: driven]
    kafkaPublisher[KafkaProductPublisher]
    calculatorAdapters[CalculatorOfficialCandidates<br>CalculatorTaxCalculator<br>CalculatorOfficialLegalBasis]
    claudeAdvisor[ClaudeAiAdvisor]
    jdbcStore[JdbcSuggestionStore]
  end

  csv --> publishCommand --> publishProducts
  produtos --> listener --> classifyProduct
  listener --> classified
  listener --> review
  recoverer --> review

  publishProducts --> productCsv
  publishProducts --> productPublisher
  classifyProduct --> suggestionCheck
  classifyProduct --> classification
  classifyProduct --> officialCandidates
  classifyProduct --> aiAdvisor
  classifyProduct --> suggestionStore
  classifyProduct --> taxCalculator
  classifyProduct --> officialLegalBasis

  productPublisher -. implemented by .- kafkaPublisher
  officialCandidates -. implemented by .- calculatorAdapters
  taxCalculator -. implemented by .- calculatorAdapters
  officialLegalBasis -. implemented by .- calculatorAdapters
  aiAdvisor -. implemented by .- claudeAdvisor
  suggestionStore -. implemented by .- jdbcStore

  kafkaPublisher --> produtos
  calculatorAdapters --> calculator
  claudeAdvisor --> claude
  jdbcStore --> postgres
```

Solid arrows are calls; a dotted line joins a port (hexagon) to the adapter that implements it, which depends on the port. The publish command and the classification service are the same jar: `publish <file>` runs the command (D8), no argument runs the service (D15).

## Publish a catalog

The command reads a UTF-8 CSV and publishes each valid product to `produtos`, keyed by its code so a product's updates share a partition (D7). Its exit code tells a script what happened (D8).

```mermaid
sequenceDiagram
  actor operator as Operator
  participant command as PublishCommand
  participant useCase as PublishProducts
  participant csv as ProductCsv
  participant publisher as KafkaProductPublisher
  participant kafka as Kafka

  operator->>command: java -jar tax-classifier.jar publish products.csv
  command->>command: read the file as UTF-8, drop a byte order mark
  command->>useCase: publish(lines)
  useCase->>csv: parse(lines)
  csv-->>useCase: valid products and rejected lines
  useCase->>publisher: publish(products)
  publisher->>kafka: send each product to produtos, key = code (acks=all, idempotent)
  publisher->>publisher: wait for every send
  useCase-->>command: published products and rejected lines
  command-->>operator: summary line, exit 0 (all published) or 1 (lines rejected, each on stderr)
  Note over operator,command: exit 2: the file cannot be read or is not UTF-8, or Kafka is unreachable
```

## Classify a product

One record per poll. The service reads the official list of the day in São Paulo, asks the AI only when no suggestion is saved for the product (D22), checks the answer against the list and the confidence threshold (D10), calculates CBS and IBS with the official calculator (D17) and adds the official legal basis (D13). The offset is committed only after the result is sent (D20).

```mermaid
sequenceDiagram
  participant kafka as Kafka
  participant listener as ClassificationListener
  participant useCase as ClassifyProduct
  participant calculator as official calculator
  participant postgres as PostgreSQL
  participant claude as Claude API

  kafka->>listener: product from produtos
  listener->>useCase: classify(product)
  useCase->>calculator: GET /dados-abertos/situacoes-tributarias/cbs-ibs?data=today
  calculator-->>useCase: official CSTs, each with its cClassTrib
  Note over useCase,calculator: kept for the latest date (D16)
  useCase->>postgres: find the suggestion saved for the code and a hash of description and NCM
  alt no saved suggestion
    useCase->>claude: description and NCM, choose from the official list
    claude-->>useCase: CST, cClassTrib, confidence and justification as JSON
    useCase->>postgres: save it, the first answer saved stands
  end
  useCase->>useCase: SuggestionCheck: in the official list, confidence ≥ 0.80
  useCase->>calculator: POST /observabilidade/regime-geral
  calculator-->>useCase: estadoItem CALCULADO or CALCULO_SIMULADO, CBS and IBS amounts
  useCase->>calculator: GET /dados-abertos/fundamentacoes-legais?data=today
  calculator-->>useCase: legal basis of the cClassTrib, if published
  Note over useCase,calculator: kept for the latest date (D16)
  useCase-->>listener: Classified
  listener->>kafka: send to produtos-classificados, key = code, and wait
  listener->>kafka: commit the offset
```

## Where each product ends

Every product read gets one result: a classification on `produtos-classificados` or a review on `produtos-revisao` with its `reason`. The AI's suggestion is never final (D27, D28).

```mermaid
flowchart TD
  record([record on produtos]) --> isProduct{product JSON?}
  isProduct -- no --> failed[FAILED with its cause]
  isProduct -- yes --> saved{suggestion saved?}
  saved -- no --> ask[ask the AI, save the answer]
  saved -- yes --> listed
  ask --> listed{CST and cClassTrib<br>in the official list?}
  listed -- no --> outside[OUTSIDE_OFFICIAL_LIST]
  listed -- yes --> confident{confidence ≥ 0.80?}
  confident -- no --> low[LOW_CONFIDENCE]
  confident -- yes --> state{calculator estadoItem}
  state -- "CALCULADO, CALCULO_SIMULADO" --> classified[(produtos-classificados<br>legal basis, CBS and IBS)]
  state -- "INCONSISTENCIA_ENTRADA, such as REG-011" --> inconsistent[INPUT_INCONSISTENCY]
  state -- NAO_IMPLEMENTADO --> notImplemented[NOT_IMPLEMENTED]
  state -- FALHA_TECNICA --> technical[TECHNICAL_FAILURE]
  ask -. fails for good .-> failed
  state -. fails for good .-> failed
  outside --> review[(produtos-revisao)]
  low --> review
  inconsistent --> review
  notImplemented --> review
  technical --> review
  failed --> review
```

A review carries the calculator's errors when the calculator rejected the item, and `cause` when the classification failed. "Fails for good" is the next diagram.

## Failures and retry

Only a calculator or an AI that may come back is retried, in place, blocking the partition so a product's updates keep their order (D24). Anything else, and a retry that runs out, goes to review with its cause (D25).

```mermaid
flowchart TD
  polled([record polled]) --> classify[classify the record]
  classify -- result sent --> committed([offset committed])
  classify -- throws --> transient{CalculatorUnavailable<br>or AiUnavailable?}
  transient -- yes --> retriesLeft{retries left?<br>6 in all}
  retriesLeft -- yes --> wait[wait 1, 2, 4, 8, 16, then 30 s<br>the partition waits too]
  wait --> classify
  retriesLeft -- no --> recoverer[ReviewRecoverer]
  transient -- "no: AiFailure, a calculator 4xx,<br>not a product's JSON" --> recoverer
  recoverer --> send{send to produtos-revisao<br>reason FAILED, cause}
  send -- sent --> committed
  send -- send failed --> rounds{3 sends failed?}
  rounds -- no --> classify
  rounds -- yes --> skipped([logged and skipped:<br>committed with no result])
```

Each new round after a failed send classifies the record again, which may pay for the AI again, so the rounds are limited (`classification.review.max-attempts`). The waits come from `classification.retry`.
