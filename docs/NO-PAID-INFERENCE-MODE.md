# AKSI no-paid inference mode

## Decision

The backend defaults to `AKSI_GENERATION_MODE=offline`. In this mode it does
not call xAI, OpenAI, or Ollama. It can use the local knowledge base, session
memory, deterministic application tools, and the separately exposed Internet
retrieval endpoints. A knowledge-base match is labelled as such; an unmatched
prompt is not presented as a generated answer.

## Modes

- `offline` (default): no language-model inference and no paid API calls.
- `ollama`: call only the operator's separately hosted Ollama endpoint.
- `auto`: opt-in mode; try configured xAI, then OpenAI, then Ollama.

Unknown mode values fail closed to `offline`.

## Status

`GET /api/chat/status` reports the selected mode and whether paid providers
or local Ollama are enabled. It never returns credentials or their values.
The status reports configuration, not successful model availability.

## Honest limitation

Offline rules and retrieval are not equivalent to a generative language model.
The free Render web-service plan is not assumed to have enough RAM/CPU to host
a useful general-purpose model. A local open-weight model must run on hardware
with sufficient resources; its inference can be free of API charges, but the
hardware and electricity are not necessarily free.

## Verification

Run the backend unit tests with:

```bash
python -m unittest discover -s tests -p 'test_*.py'
```
