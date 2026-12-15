# models/

Model **configs** live here. Model **weights** do not belong in the repo — store them on the data drive, e.g. `G:\NebulaOne\models` (Ollama's own blob store is managed by Ollama; point `OLLAMA_MODELS` at it).

## L1 actor (M2, text-in)

Selected on this card by the M2 bench (see the root README): **`qwen3:4b-instruct-2507-q4_K_M`** (2.5 GB, text) — 5/5 scripted tasks on the virtual desktop, per-step latency p50 ~209–213 ms, p95 ~244–248 ms on the RTX 4070 SUPER.

```powershell
$env:OLLAMA_MODELS = 'G:\NebulaOne\models'
ollama serve
ollama pull qwen3:4b-instruct-2507-q4_K_M
```

`hf.co/ggml-org/Qwen2.5-Omni-3B-GGUF:Q4_K_M` (3.6 GB) was also pulled and evaluated with the same production actor; it scored 1/5 on the M2 bench (valid DSL for simple clicks, but unreliable multi-step instruction following and state tracking in text-only mode). It is kept in the store for the later omni (audio/vision) path but is not the L1 text actor:

```powershell
ollama pull hf.co/ggml-org/Qwen2.5-Omni-3B-GGUF:Q4_K_M
```

Any Ollama model can be swapped in with `--model` / `NEBULAONE_L1_MODEL`.

## Tier plan (see `../NEBULAONE_PLAN.md` §4)

- Tier A (default): 3–4B actor Q4 — ~4–5.5 GB VRAM including image/KV headroom
- Tier B: Tier A + guard classifier + 2B verifier — ~5.5–7.5 GB
- Tier C (stretch): Qwen2.5-Omni-7B / UI-Mate-9B Q4 — ~7.5–10 GB, GPU-heavy apps closed
