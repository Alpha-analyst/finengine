# finengine

The shared engine behind [FinAudit AI](https://github.com/Alpha-analyst/finaudit-ai) and [Business Detective AI](https://github.com/Alpha-analyst/business-detective).

* Reads PDF and Excel files and keeps the page each number came from.
* Does every calculation in exact Decimal maths. The AI never calculates.
* Evaluates Excel formulas, so stale and hard-coded cells can be checked.
* Repairs annual-report PDFs whose fonts scramble the digits.
* Optional AI layer: local (Ollama) or any OpenAI-compatible API. Off by default.

```bash
pip install "finengine @ git+https://github.com/Alpha-analyst/finengine.git"
```

MIT licence.
