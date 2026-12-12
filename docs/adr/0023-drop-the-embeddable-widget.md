# ADR-0023: Drop the embeddable widget and client tools

- **Status:** Proposed
- **Date:** 2026-12-12
- **Supersedes:** the widget parts of ADR-0012 (client tools), ADR-0013 (widget keys) and ADR-0015
  (the `<ovas-agent>` web component)

## Context

ADR-0015 planned an embeddable web widget so site owners could put an agent on their site. ADR-0013
gave widgets per-agent public keys and allowed origins, and ADR-0012 added client tools, which are
delivered as events to the page embedding the widget. The maintainer has redefined v1 as a studio
you run locally with local models: you build flows (including with the assistant), give them
skills and tools, and integrate a few providers (`spec/product` 2.0.0/3.0.0). Deploying agents to
other people's websites is not part of that goal, and the widget is not wanted (#92).

## Decision

There is no embeddable widget: no `packages/widget`, no widget keys, no `/widgets` API and no
`widget` session channel. Client tools are dropped with it, since the widget was the only page they
could reach. Agents are reached through the studio console (voice and text) and the API. Product
FR-21 and FR-30 are removed in `spec/product` 3.0.0.

## Consequences

- Less surface to build and secure: no public keys, no origin checks, no third-party page events.
- Nobody can talk to an agent from outside the studio without the API. A future channel (phone in
  v2, or a widget after all) needs a new ADR and spec.
- The remaining tool types are webhook, MCP and built-in.

## Alternatives considered

- Keep the widget as v1.x (`spec/product` 2.0.0): this leaves a requirement nobody plans to build.
