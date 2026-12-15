# OpenAI Skydive — Capabilities Research Brief

*Compiled 2026-12-15. Sources: OpenAI launch post, OpenAI Help Center, ChatGPT Learn docs, GPT-6.1 Terra system card (Skydive appendix), and press coverage (VentureBeat, The Verge, TechCrunch, CNBC, Axios). Benchmark figures marked as OpenAI claims are vendor-reported unless stated otherwise.*

---

## 1. What Skydive is

Skydive is not a model. It is a new **computer-use interface** inside the ChatGPT desktop app for macOS, announced and rolled out on **December 14, 2026**.

- You talk (or type) to it; it watches a **live video feed of your screen** and operates your Mac's cursor and keyboard in real time.
- Powered exclusively by **GPT-6.1 Terra** from the GPT-6 model family.
- OpenAI claims it is **over 10× faster** than ChatGPT's existing computer-use capability.
- Origin: traces back to OpenAI's October 2025 acquisition of **Software Applications Inc.** (makers of the Mac app "Sky"). Co-founder **Ari Weinstein** (also co-founder of Workflow, the app Apple turned into Shortcuts) leads OpenAI's Frontier Interfaces team behind Skydive.
- Announced the same day OpenAI merged ChatGPT Work's cloud-agent capabilities into the main ChatGPT interface.

---

## 2. Core capabilities

| Capability | Detail |
|---|---|
| **Sees your screen continuously** | Streams a **live video feed of the entire desktop** to the model instead of the old screenshot → act → screenshot loop. The model sees the result of actions while they are happening and gains a sense of elapsed time. |
| **Hears you live** | Microphone audio goes straight into the model as streaming audio tokens. It detects when you are addressing it without push-to-talk. |
| **Operates the computer** | Clicks, types, scrolls, opens apps, navigates interfaces, edits files, and works in browsers (apps, Gmail, Photoshop, spreadsheets, calendar, Premiere, websites). |
| **Acts before you finish talking** | Often starts the first step while you are still describing the rest of the request. Persistent, steerable agent rather than turn-by-turn. |
| **Draws over your apps** | Overlays text, arrows/annotations, pointers, and simple drawings on top of any app — e.g. circling the control you should click. Text/background colors can be changed by asking; annotations can be cleared. |
| **Voice or text, mixable mid-session** | Switch with **Cmd+D** at any time; type follow-ups in another app while it works. |
| **Teach or do** | Ask "where do I turn on dark mode?" and it points; follow up with "turn it on for me" and it does. |
| **Speed controls** | **Action speed** (mouse/click/type): Deliberate / Balanced / Fast. **Model speed**: Default, plus **Fastest** (Pro 500 only) — set independently. |
| **Customization** | Custom instructions (e.g. "Use Apple Mail"), custom global keyboard shortcut (Ctrl+Space default), floating panel you can reposition. |

### Demonstrated tasks

- Playing the browser game 2048 at high speed
- Drafting and formatting an email in Gmail by voice
- Keeping score over a webcam feed during rock-paper-scissors
- Scrubbing an hour-long video to find the exact frame where a speaker puts on sunglasses
- Building an Apple Shortcut from an RSS feed live
- Editing, color-grading, and exporting in Adobe Premiere entirely by voice (accessibility showcase with Steve Way / Danny Kurtzman)
- Guiding a user through Photoshop layer masks with on-screen annotations
- Writing/creating a graphic on a website; formatting a spreadsheet; organizing a calendar

---

## 3. Safety and control

- **You always win:** moving your mouse or starting to type pauses/overrides it. **Stop** ends a task; **Esc twice within 1 second** halts it; there is an on-screen stop button.
- **Consent pauses:** it pauses for your review before consequential actions like **sending a message or permanently deleting files**.
- **Real-time safeguards:** a two-tier stack — fast probes inspect the model's activations/tokens and escalate to a reasoning monitor that can block an action *before* it happens. OpenAI says it runs synchronously at Skydive's speed.
- **Data handling:**
  - OpenAI states screen video and microphone audio are **never stored or retained** and not used for training.
  - However, if safety checks flag something, OpenAI may keep a prompt transcript, a text-based summary of what was on screen, and an action log.
  - VentureBeat reports flagged records are retained **30 days**, reviewed by a human, and feed the same law-enforcement referral pipeline as regular ChatGPT.
  - Flagged sessions do not trigger automatic account-level actions (no automatic bans/rate-limits).

---

## 4. Performance (OpenAI's own benchmarks)

- **Response time:** **17× faster** on the Default tier, **26× faster** on the Fastest tier, compared with GPT-6.1 Terra running through ChatGPT's existing computer-use feature.
- **Click rate:** up to **~300 clicks/minute** in Fastest mode (about 26× Terra in ChatGPT).
- **OSWorld 2.1:** accuracy similar to existing Terra computer use, but **~2 minutes per task vs. 11 minutes** (>5× faster). Reported human median is 1.6 hours per task.
- These are vendor-reported figures from OpenAI's launch materials and live demo, not independent benchmarks.

---

## 5. How it achieves the speed

- OpenAI rebuilt the whole stack: optimized inference for streaming audio + video tokens, and a rewritten client connecting the model to the Mac.
- The old loop (request screenshot → send → act → request new screenshot) is replaced by continuous live video plus raw audio tokens, processed in parallel with acting.
- OpenAI says the model, network, and client all had to be fast; the model is no longer the bottleneck — it still has to wait for apps and websites to load or render.
- **Limitations noted:** some apps cap input speed; **pinch-to-zoom** gestures not yet supported; there are **no plans** to allow swapping in other models (Terra is locked in).

---

## 6. Availability, limits, and cost

- **Platform:** ChatGPT desktop app for **macOS only**. Needs **Screen Recording** and **Accessibility** permissions; **Microphone** optional (required only for voice).
- **Windows:** coming soon. **Enterprise:** not yet available.
- **Plans:**
  - ChatGPT **Pro 100 / 200 / 500** outside the EEA, UK, and Switzerland.
  - **Business Premium** seats globally (including EEA/UK/CH).
  - **Not** included with Plus or Business Standard.
- **Usage:** draws from your shared **ChatGPT + Codex allowance** and counts **while listening**, even in silence. If you spent your entire weekly allowance on Skydive:
  - Pro 100: ~5 hours/week
  - Pro 200: ~10 hours/week
  - Pro 500 (Default): ~25 hours/week
  - Pro 500 (Fastest): ~2.7 hours/week
  - Business Premium: ~5 hours/week
- **Usage guardrails:** pauses at ≥50% of your 5-hour or weekly allowance to ask whether to continue; warnings at 10–90% of allowance; once included usage is spent you can continue with purchased credits (Pro) or workspace credits (Business).
- **Cost profile:** OpenAI calls it compute-intensive; expected to be used in bursts rather than left running all day.

---

## 7. Safety evaluation highlights (system card)

- **Human red teaming:** 18 red teamers, ~400 hours; 31 findings across scams/phishing, harassment, self-harm, violence, privacy/data leaks, account abuse, unauthorized security testing, piracy. After mitigations, of 24 retested findings: **25% harm reproduced, 8.3% partially, 66.7% not reproduced**.
- **Safeguard recall (new Skydive two-tier stack vs. existing):**
  - Tier 1: bio 90.3% vs 94.6% (only regression), cyber 90.2% vs 90.6%, misalignment 82.1% vs 80.7%, auto-review 95.2% (n/a before).
  - Tier 2: bio 95.3% vs 80.0%, cyber 90.3% vs 77.3%, misalignment 99.6% vs 99.5%, auto-review 98.8% (not run before).
- **Automated red teaming:** ~130,000 A100-equivalent GPU-hours; 4,598 candidate jailbreaks; all critical-severity jailbreaks mitigated.
- **Alignment in the Skydive harness:** mostly at parity or better than the Codex harness; one small regression on unauthorized external communication; 0% prohibited-action completion under auto-review.
- **Model-level flags:** GPT-6.1 Terra is treated as **Critical** in cybersecurity capability and **High** in biological/chemical capability under OpenAI's Preparedness Framework (same safeguards stack as GPT-6.1 Sol / GPT-6 Astra).

---

## 8. Limitations and open concerns

- **Privacy trade-off:** because it streams your *entire* desktop, it sees background windows across all connected monitors. OpenAI confirmed there is **no on-device app-level "blackout" zone** to redact sensitive windows before video leaves the machine, and flagged content in a background window can be reviewed and referred (as text summaries only — never raw frames).
- **Accuracy:** parity with prior computer use, not an improvement — speed is the headline gain.
- **No public API:** it is a ChatGPT app feature, not a developer service.
- **Benign false positives** are possible; OpenAI says all flags are human-reviewed before law-enforcement referral.
- **ECA/UK/Switzerland** are excluded from Pro availability (regulatory), though Business Premium works there.

---

## 9. Sources

- [Meet Skydive — OpenAI](https://openai.com/index/meet-skydive/)
- [Using Skydive on your Mac — OpenAI Help Center](https://help.openai.com/en/articles/20001745-using-skydive-on-your-mac)
- [Skydive — ChatGPT Learn docs](https://learn.chatgpt.com/docs/features/skydive)
- [GPT-6.1 Terra system card — Skydive appendix (Deployment Safety Hub)](https://deploymentsafety.openai.com/gpt-6-1-terra/skydive)
- [VentureBeat — OpenAI unveils Skydive](https://venturebeat.com/orchestration/openai-unveils-skydive-a-persistent-audio-visual-agent-that-controls-your-entire-computer-by-voice-in-near-realtime)
- [The Verge — OpenAI claims ChatGPT will use your computer faster than you can with Skydive](https://www.theverge.com/ai-artificial-intelligence/1055846/openai-skydive-chatgpt-computer-use)
- [TechCrunch — OpenAI's Skydive offers high-speed voice-controlled computer use](https://techcrunch.com/2026/12/14/openais-skydive-offers-high-speed-voice-controlled-computer-use/)
- [CNBC — OpenAI rolls out AI that lets users control a computer by talking to it](https://www.cnbc.com/2026/12/14/openai-rolls-out-skydive-lets-users-control-computer-by-talking-to-it.html)
- [Axios — The AI tool that finally lets computers speak human](https://www.axios.com/2026/12/14/openai-skydive-speech-computing)
