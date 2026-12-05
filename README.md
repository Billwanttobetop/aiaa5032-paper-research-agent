# AIAA5032 Paper Research Agent

Final coursework project: a local research assistant with a chat workspace, folder-based papers and notes, PDF reading, evidence comparison, and a separate live workflow view. This public repository contains the runnable submission, tests and demonstration cases. Presentation slides and personal course materials are excluded.

## Run locally

Python **3.10–3.13** is supported. Python **3.12** is recommended. Install Python 3.12 first, then:

```sh
git clone https://github.com/Billwanttobetop/aiaa5032-paper-research-agent.git
cd aiaa5032-paper-research-agent
sh scripts/bootstrap.sh
.venv/bin/python run.py --port 8770
```

Open <http://127.0.0.1:8770>. The service binds to this computer only. Use `?lang=en` for English interface labels. The standard interface uses Chinese labels.

If Python 3.12 has a different executable name, pass its full path using `PYTHON312`. Alternatively create a virtual environment using a supported Python and install `requirements.txt`. Local compiled dependency folders are never distributed.

## Supply your own API key

Open **Settings** in the application and enter your own DeepSeek API key. The server stores it only in the ignored local `.env` file, with owner-only permissions. The settings API returns configuration status, never the saved key. Saving an empty value removes the key.

You can also copy `.env.example` to `.env` and edit it locally. Never commit `.env`. DeepSeek official Search/Fetch and model calls require your account's access and may incur charges. A successful chat call does not guarantee Search/Fetch access. If search fails or returns a partial result, the interface preserves obtained results and reports the stop reason. Without a key, Full10 evidence and deterministic comparison cases remain available.

## Use the workspace

1. Open a local folder as a project. The left sidebar keeps its conversations separate from other projects.
2. Ask a research question to discover papers. D plans the depth, calls search, passes available original material through evidence retrieval and C comparison, then checks coverage before expanding.
3. Select PDFs or notes in the right sidebar to attach them to a question. Ask to read or compare them, or ask for related work using the selected papers as seeds.
4. Open a PDF or citation to read it while continuing the same conversation.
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

See [demo/README.md](demo/README.md). The submission includes a small dedicated sample project and reproducible cases for text research, paper-seeded research, exact condition repair, and unresolved evidence. Recorded traces are dated historical evidence and never act as new live answers. Live search results, timings and step counts can change.

## Limits

This is a local classroom application. General web sources may be unavailable or provide insufficient text. Image-to-paper research is not implemented. The Full10 upstream parsing pipeline is not in A's supplied package. Idea chat without selected evidence is explicitly unverified. The current latest-run display is process-wide, so run one classroom demonstration at a time.
