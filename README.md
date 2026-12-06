# AIAA5032 Paper Research Agent

Final coursework project: a local research assistant with a chat workspace, folder-based papers and notes, PDF reading, evidence comparison, and a separate live workflow view. This public repository contains the runnable submission, tests and demonstration cases. Presentation slides and personal course materials are excluded.

## Start the app

[**▶ Start after setup**](#start-after-setup) · [**First-time setup**](#first-time-setup)

Download with **Code → Download ZIP** and extract it, or clone:

```sh
git clone https://github.com/Billwanttobetop/aiaa5032-paper-research-agent.git
cd aiaa5032-paper-research-agent
```

GitHub hosts the source. Run the following launch files on your own computer.

### First-time setup

Install **Python 3.12** from [python.org](https://www.python.org/downloads/), then:

| Computer | Configure once | Start each time |
| --- | --- | --- |
| macOS | Double-click **Setup.command** | Double-click **Start.command** |
| Windows | Double-click **Setup.bat** | Double-click **Start.bat** |
| Linux | `sh scripts/bootstrap.sh` | `sh start.sh` |

Windows setup uses the Python Launcher (`py`), included with the standard Python installer. Setup creates a local `.venv` and installs dependencies, using the internet. If your environment is already configured, skip setup.

If an extracted macOS `.command` file cannot execute, open Terminal in the project folder and run `chmod +x Start.command Setup.command`, or use `sh start.sh`. Some ZIP extractors remove executable permissions.

### Start after setup

**Double-click Start.command (macOS) or Start.bat (Windows).** The launcher checks the environment, starts the service and opens the browser when ready. Daily use needs no terminal command or environment activation.

- Keep the terminal window open. Press **Ctrl+C** there to stop the app.
- Starting the same project again opens its existing page instead of creating another server.
- If a different service or project copy occupies the port, the launcher reports the conflict. It does not close that service or silently change ports.
- Missing dependencies prompt you to run Setup. Recreate `.venv` on a new computer instead of copying it.

The page opens at <http://127.0.0.1:8770>. Open **Settings** to enter **your own** DeepSeek key. The app can open without a key; Full10 evidence examples remain available.

Optional commands in the project folder:

```sh
# Linux / macOS
sh start.sh --check
sh start.sh --port 8771

# Windows
Start.bat --check
Start.bat --port 8771
```

Use `?lang=en` in the browser address for English labels. Existing environments support Python 3.10–3.13. Setup uses the recommended Python 3.12. If its executable has another name on macOS/Linux, use `PYTHON312=/full/path/python3.12 sh scripts/bootstrap.sh`.

## Supply your own API key

Open **Settings** in the application and enter your own DeepSeek API key. The server stores it only in the ignored local `.env` file, with owner-only permissions. The settings API returns configuration status, never the saved key. Saving an empty value removes the key.

You can also copy `.env.example` to `.env` and edit it locally. Never commit `.env`. DeepSeek official Search/Fetch and model calls require your account's access and may incur charges. A successful chat call does not guarantee Search/Fetch access. If search fails or returns a partial result, the interface preserves obtained results and reports the stop reason. Without a key, Full10 evidence and deterministic comparison cases remain available.

## Use the workspace

1. Open a local folder as a project. The left sidebar keeps its conversations separate from other projects.
2. Ask a research question to discover papers. D plans the depth, calls search, passes available original material through evidence retrieval and C comparison, then checks coverage before expanding.
3. Select PDFs or notes in the right sidebar to attach them to a question. Ask to read or compare them, or ask for related work using the selected papers as seeds.
4. Open a PDF or citation to read it with the same chat in the right sidebar. Hide or expand that sidebar as needed.
The workspace navigation stays visible as the conversation scrolls. After sending a question, the answer bubble immediately shows one progress line based on the current request’s real tool activity. The final answer replaces that line. Source excerpts support safe Markdown formatting.

5. Switch from **Chat** to **Workflow** to inspect the actual run. Each step names A/B/C/D or an auxiliary service. A single latest public model output line remains visible. Expand a step only when input/output detail is needed.

## What each module does

| Module | Current implementation | Contribution boundary |
| --- | --- | --- |
| A | Teammate Full10 v1 SDK, structured records and evidence | Yehang Zhang's unchanged 259-file corpus. Full10 has 10 papers. New external documents use a labelled D adapter. |
| B | Teammate Module B GitHub v2, including SourceAware retrieval | Liujun Yang's unchanged 13-file delivery. The UI calls its retrieval API. |
| C | Source-bound method alignment, comparability checks and arithmetic | Seven unchanged files from the Codex-generated team framework baseline. Jialong Du's independent contribution remains unverified. |
| D | Research planning, bounded follow-up, exact-reference repair, project/UI integration and execution tracking | Guo Xuan's scope, developed with Codex assistance. |

See [PROVENANCE.md](PROVENANCE.md) and [source hashes](provenance/module_hashes.json). A/B/C algorithm snapshots are preserved. No claim of independent C authorship follows merely from receiving the same framework archive twice.

## Evidence and stopping rules

Full10 facts retain their paper ID, source version, evidence ID and physical PDF page. External Search snippets support discovery only. The D document adapter labels fetched web text or an abstract separately, with its source URL and logical text position. It never invents a PDF page or attributes new-PDF parsing to A's frozen SDK.

Research compares supported research-problem and method fields. These alignments do not establish citation links, causality or numerical superiority. The current research adapter reviews at most four unique papers across two review rounds, with at most four model comparison calls. Search has its own bounded query budget. C gaps can trigger a targeted branch. D stops on sufficient coverage, no new information, service failure or budget. Partial results and unresolved issues remain explicit.

For numeric comparisons, D asks A for exact missing condition references and reruns unchanged C. Known incompatible conditions produce `mismatched` and no numerical ranking. Genuinely unknown upstream conditions stay `unknown`.

## Verification

From the repository root, with dependencies installed:

```sh
.venv/bin/python -B -m unittest discover
.venv/bin/python -B -m module_a.verify_full10
.venv/bin/python -B demo/verify_modules.py
.venv/bin/python -B -m module_d.smoke
.venv/bin/python -B -m ui.smoke
```

The test suite runs without a real key. HTTP smoke tests isolate temporary projects and mock external providers, while exercising the real A/B/C integration. Unit/HTTP tests are distinct from the dated live API runs in `demo/`.

## Demonstrations

See [demo/README.md](demo/README.md) and the [中文演示指南](demo/中文演示指南.md). Classroom questions default to Chinese; `--lang en` preserves English cases. The submission includes a small dedicated sample project and reproducible cases for text research, paper-seeded research, exact condition repair, and unresolved evidence. Recorded traces are dated historical evidence and never act as new live answers. Live search results, timings and step counts can change.

## Limits

This is a local classroom application. General web sources may be unavailable or provide insufficient text. Image-to-paper research is not implemented. The Full10 upstream parsing pipeline is not in A's supplied package. Idea chat without selected evidence is explicitly unverified. The current latest-run display is process-wide, so run one classroom demonstration at a time.

### Answer language

The web app defaults to Simplified Chinese explanations, comparisons and summaries. Paper titles include a Chinese translation alongside the original. D translates supported A/B/C output for display while retaining source quotations, page numbers, numeric values and verification labels. Translation failures are disclosed and the original remains available. The local translation cache (`data/presentation_cache.json`) is ignored by Git. Existing chats are not rewritten in bulk. Use `?lang=en` for English interface labels.


### Complete answers and live workflow demonstration

D produces a fuller Chinese explanation after verification: a direct conclusion, per-paper evidence, cross-paper comparison, limits, unresolved items and next steps. The bounded model-assisted summary uses known fields and attaches only actual source references; it is a presentation layer, not a new C verification result. Numeric mismatches and unknown conditions retain C's original decisions. Click an inline source reference to open the matching PDF page or source URL.

In the workflow view, **Follow latest** keeps new real calls in view while module status and the latest public model line remain visible. Turn it off to inspect earlier steps. Identical completed traces keep their DOM stable so expanded steps and scrolling remain usable. Full10 PDF reuse requires matching the exact source hash; unrelated PDF files continue through the local document adapter. See the [Chinese demo guide](demo/中文演示指南.md) for fuller classroom prompts. Videos and slide decks stay outside this public submission repository.
