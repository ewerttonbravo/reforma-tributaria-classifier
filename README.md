# reforma-tributaria-classifier

[![CI](https://github.com/ewerttonbravo/reforma-tributaria-classifier/actions/workflows/ci.yml/badge.svg)](https://github.com/ewerttonbravo/reforma-tributaria-classifier/actions/workflows/ci.yml)

Suggests the CST and `cClassTrib` of each product in a catalog for Brazil's consumption tax reform (CBS, IBS) and checks them against the official tax calculator of the Receita Federal. A suggestion is never a final classification: an accountant confirms it. Built and tested against the official calculator at tag `1.6.1` (commit `150cccb`).

## The problem

Under the consumption tax reform (LC 214/2025), every product a company sells needs a CST and a `cClassTrib` for CBS and IBS. Today an accountant picks them item by item, and a wrong pick is a wrong tax. Those who would use a tool for it are accounting offices, ERP software houses and the small and medium businesses adapting their catalogs.

This service reads the catalog, has an AI suggest the classification of each product from the official list, checks it with the official calculator and hands each product to the accountant either classified, with its justification, the official legal basis when one is published and the CBS and IBS amounts, or flagged for review with the reason.

## Why an AI

The product's NCM does not settle the choice. On 2027-03-10, calculator `1.6.1` lists 164 `cClassTrib` and accepts 144 to 149 of them for every NCM in force; 84.0% of the NCMs are in no annex and keep all 144 that accept any NCM. A lookup table from NCM to `cClassTrib` cannot pick one: telling them apart means reading the product's description against the codes' descriptions. Measure it yourself, with Python 3 and [the official calculator running](docs/running.md#run-the-official-calculator) at `CALCULATOR_BASE_URL` (`http://localhost:8080/api/calculadora` by default):

```sh
python3 scripts/measure-ncm-options.py    # about 3.5 min; stops if the calculator is not 1.6.1
```

So the AI reads the description, but it never chooses freely. It gets the official list for the day and must answer inside it, with a justification and a confidence; an answer outside the list or below the confidence threshold goes to review. The calculator then checks the code against the NCM (`REG-011`) and calculates the tax, and the legal basis comes from the calculator, never from the AI. See [design D27 to D29](docs/design.md#decisions).

## Tax liability

A wrong CST or `cClassTrib` means a wrong tax, owed by the company that uses it. Every result here is a suggestion, with the AI's justification and confidence and the official legal basis, for an accountant to confirm; what the service cannot settle goes to review with its reason. The amounts from 2027 are a simulation on the rates of the configuration. This is a personal reference project on fictitious products, not tax advice. See [design D28](docs/design.md#decisions).

## How it works

```mermaid
flowchart LR
  csv[products CSV] -->|publish command| produtos[(produtos)]
  produtos --> service[classification service]
  service <-->|official list, calculation, legal basis| calculator[official calculator 1.6.1]
  service <-->|chooses from the official list| ai[Claude claude-haiku-5-5]
  service <-->|saved suggestions| db[(PostgreSQL)]
  service -->|calculated| classified[(produtos-classificados)]
  service -->|outside the list, low confidence, rejected by the calculator, failed| review[(produtos-revisao)]
```

The components, the publish and classification flows, where each product ends and how failures are retried are drawn in [flows](docs/flows.md).

Each product is keyed by its code, so its updates stay in order. The service commits each offset after publishing the result, asks the AI once per product (a repeated product reuses its saved suggestion), retries an unavailable calculator or AI in place and sends what it gives up on to review. The decisions are in [design](docs/design.md), their costs in [trade-offs](docs/trade-offs.md) and how to break each failure scenario by hand in [failure scenarios](docs/failure-scenarios.md).

## Engineering

A classification takes seconds and depends on two services that fail, so products travel through Kafka ([design D26](docs/design.md#decisions)). Each guarantee below is proven by a test against a real broker and database (Testcontainers), with the AI and the calculator faked, and all but one can be broken by hand:

| Scenario | Guarantee | Test (`ClassificationListenerTest`) | By hand |
|---|---|---|---|
| Service dies before publishing | The product is classified again; the offset is committed only after the result is sent | `productIsClassifiedAgainWhenTheServiceDiesBeforePublishing` | [crash](docs/failure-scenarios.md#crash-before-publishing-task-10) |
| Duplicate message | The paid AI call happens once; the saved suggestion is reused | `repeatedProductDoesNotCallTheAiAgain` | [duplicate](docs/failure-scenarios.md#duplicate-message-task-11b) |
| Calculator down and back | Blocking retry recovers once it is back; the exponential backoff is set in `classification.retry` | `unavailableCalculatorIsRetriedUntilItComesBack` | [down and back](docs/failure-scenarios.md#calculator-down-and-back-task-12b) |
| Permanent failure | The product goes to `produtos-revisao` with its cause | `permanentFailureGoesToReviewWithItsCause`, `exhaustedRetryGoesToReview` | [permanent](docs/failure-scenarios.md#permanent-failure-task-13) |
| `cClassTrib` not linked to the NCM | The calculator's `REG-011` sends it to review | `cClassTribNotLinkedToTheNcmGoesToReviewWithTheCalculatorError` | — |
| Two updates of one product | Processed in order | `updatesOfTheSameProductAreClassifiedInOrder` | [ordering](docs/failure-scenarios.md#updates-of-the-same-product-task-14) |
| One of two instances dies | Nothing lost, nothing duplicated | `nothingIsLostNorDuplicatedWhenAnInstanceDies` | [rebalance](docs/failure-scenarios.md#rebalance-with-two-instances-task-15) |

The tax rules live in a domain that depends on no framework, with the AI and the calculator behind ports; ArchUnit enforces the layering. The build fails below 100% line, branch and mutation coverage (PIT) in `domain` and `application`. No test calls the Claude API or needs the calculator running: the calculator's responses are recorded from the pinned release and replayed.

## Quick start

Requires JDK 25 and a running Docker engine ([with Colima](docs/running.md#build-and-test)). Build and run every test and gate:

```sh
./mvnw verify
```

Classify the sample catalog of fictitious products end to end, with [the official calculator running](docs/running.md#run-the-official-calculator) and a Claude API key. It starts from an empty broker and database: `down` deletes earlier results and saved suggestions.

```sh
docker compose down && docker compose up -d
ANTHROPIC_API_KEY=... scripts/run-sample.sh    # about 10 paid calls to claude-haiku-5-5
```

Each step on its own, the configuration and the exit codes are in [running](docs/running.md).

## Status

Every scenario of the scope is covered: duplicate message, calculator down and back, permanent failure, `cClassTrib` not linked to the NCM, ordering per product and rebalance with two instances. See the [roadmap](docs/roadmap.md).
