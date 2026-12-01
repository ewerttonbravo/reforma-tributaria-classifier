# reforma-tributaria-classifier

[![CI](https://github.com/ewerttonbravo/reforma-tributaria-classifier/actions/workflows/ci.yml/badge.svg)](https://github.com/ewerttonbravo/reforma-tributaria-classifier/actions/workflows/ci.yml)

Suggests the CST and `cClassTrib` of each product in a catalog for Brazil's consumption tax reform (CBS, IBS) and checks them against the official tax calculator of the Receita Federal. A suggestion is never a final classification: an accountant confirms it. Built and tested against the official calculator at tag `1.6.1` (commit `150cccb`).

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

## Status

Every scenario of the scope is covered: duplicate message, calculator down and back, permanent failure, `cClassTrib` not linked to the NCM, ordering per product and rebalance with two instances. See the [roadmap](docs/roadmap.md).

