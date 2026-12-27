# tmd usage

`tmd` converts documents to token-efficient Markdown for LLM context windows. It runs from the command line, or you can launch the web UI locally with `tmd ui`.

This page covers the full CLI surface.

```bash
tmd --help            # list all subcommands
tmd <command> --help  # help for a specific subcommand
tmd --version
```

Bare `tmd` with no arguments runs `tmd convert` with default source/output directories (`in/` or `input/` relative to the project root).

After each conversion, the tool reports token counts:

```
Converted report.pdf -> report.md (142,000 -> 12,400 tokens)
TOTAL (142,000 tokens) -> (12,400 tokens) [-91.3%]
```

The "before" count comes from the raw file size, not from parsing the file. It reflects the entire PDF/DOCX/etc. This is intentional: the number tells you how much context the original would have consumed.

---

## `tmd convert`: batch file conversion

Convert one or more files, folders, or glob patterns.

```bash
tmd convert input/
tmd convert report.pdf -o out/
tmd convert 1.pdf 2.pdf 3.docx -o out/
tmd convert docs/ --recursive
tmd convert docs/ -e pdf,docx,html
tmd convert report.pdf --strip-headers-footers
tmd convert report.pdf --write-images --image-path imgs/
tmd convert report.pdf --pages 0,1,2
tmd convert report.pdf --page-separators
tmd convert docs/ --clip
```

| Flag | Default | Meaning |
|---|---|---|
| `SOURCE...` | (required) | One or more space-separated directories, file paths, or glob patterns |
| `-o, --output DIR` | `output` | Output directory |
| `--loc DIR` | none | Target folder (e.g. `--loc=outputs` or `--loc=.` / `--loc=""` for current directory) |
| `-r, --recursive` | off | Recurse into subdirectories |
| `-e, --extensions` | all supported | Comma-separated extension filter (e.g. `pdf,docx`) |
| `--strip-headers-footers` | off | Strip running headers and footers from each page |
| `--keep-boilerplate` | off | Keep repeating page furniture (headers, footers, page numbers) that is auto-stripped |
| `--write-images` | off | Extract embedded images to disk |
| `--image-path DIR` | auto | Where to write extracted images |
| `--pages` | all | Comma-separated zero-based page indices (e.g. `0,1,4`) |
| `--page-separators` | off | Mark supported page or slide boundaries in Markdown |
| `--clip` | off | Direct pipe: copy converted Markdown straight to clipboard without writing files to disk |

Unsupported formats exit with code `1` and print a clear message. If a required optional package is missing, the error tells you exactly what to install.

### Page separators

Use `--page-separators` with `convert` or `merge`, or enable **Page separators** in the upload settings of the web UI. The option is off by default. For example:

```markdown
=========== Page 1 ================

First page content.

=========== Page 2 ================

Second page content.
```

PDF and other paginated PyMuPDF inputs use their extracted page boundaries; PPTX uses slide boundaries. DOCX starts at page 1 and follows explicit page breaks and page-break-before paragraphs in the document body. It does not calculate automatic layout pagination, and breaks inside tables are not tracked. Other formats, including plain text, do not gain inferred pages. Page numbers are one-based original numbers, reset per input; PDF page selection uses zero-based indices. Existing file separators remain unchanged.

Markers count toward token budgets and may be removed by pruning. In a `--dedup` merge with this option enabled, repeated page markers are retained. `--no-convert` uses raw input and does not insert markers.

---

## `tmd watch`: hot-folder daemon

Watches a directory and converts new files as they appear.

```bash
tmd watch -s inbox/ -o output/
tmd watch --clip                     # copy each result to clipboard
tmd watch --once                     # convert existing files and exit
tmd watch --poll-interval 3.0
```

| Flag | Default | Meaning |
|---|---|---|
| `-s, --source DIR` | `inbox` | Directory to monitor (created if missing) |
| `-o, --output DIR` | `output` | Output directory |
| `--poll-interval SECONDS` | `2.0` | Stability wait before converting a file (lets in-progress copies finish) |
| `--clip` | off | Copy each result to the clipboard |
| `--once` | off | Process existing files in the source folder and exit |
| `--budget N` | off | Prune each converted file to fit a hard token budget |
| `--keep-boilerplate` | off | Keep repeating page furniture (headers, footers, page numbers) that is auto-stripped |
| `--strip-headers-footers`, `--write-images`, `--image-path`, `--pages` | | Same as `convert` |

`Ctrl+C` stops the watcher cleanly (exit code `0`). Per-file failures are logged and never stop the loop.

---

## `tmd fetch`: web page to Markdown

Fetches a URL, strips navigation, ads, and boilerplate, and saves the article text as Markdown.

```bash
tmd fetch https://example.com/article
tmd fetch https://example.com/article -o output/
```

| Flag | Default | Meaning |
|---|---|---|
| `URL` | (required) | Web page URL |
| `-o, --output DIR` | `output` | Output directory |

The output filename is derived from the page title or hostname.

---

## `tmd repo`: directory to a single manifest

Collapses a repository or project directory into one Markdown file with a directory tree and per-file contents, respecting `.gitignore` rules.

```bash
tmd repo ./my-project -o output/
tmd repo ./my-project --exclude "*.lock" --exclude "build/"
```

| Flag | Default | Meaning |
|---|---|---|
| `DIRECTORY` | (required) | Repository root path or Git URL |
| `-o, --output DIR` | `output` | Output directory |
| `-f, --full` | off | Include full source code contents for all files |
| `--exclude PATTERN` | none | Extra gitignore-style exclude pattern (repeatable) |

Output structure:

```markdown
# Repository: my-project

## Tree
  src/
    main.py
    registry.py

## Files

=== FILE: src/main.py ===
<file contents>

=== FILE: src/registry.py ===
<file contents>
```

Binary files are skipped automatically.

---

## `tmd combine`: join PDFs or images without Markdown

Use `combine` to create one PDF from PDFs, or one horizontal image from images. Unlike `tmd merge`, it does not convert inputs to Markdown, add a table of contents, or count tokens.

```bash
tmd combine chapter2.pdf chapter1.pdf -o book.pdf
tmd combine left.jpg middle.png right.gif -o strip
tmd combine left.png right.png -o strip --format png
tmd combine left.png right.png -o strip.png --format png --border 4
```

| Argument or flag | Default | Meaning |
|---|---|---|
| `INPUTS...` | (required) | At least two explicit, existing files, all PDFs or all images |
| `-o, --output FILE` | (required) | New output path; its parent directory must already exist |
| `--format FORMAT` | inferred from output suffix, or `webp` for extensionless image output | `pdf`, `png`, or `webp`; must agree with any supplied suffix |
| `--border PIXELS` | `0` | Non-negative integer width of the black separator between images |

Inputs are used exactly in the order supplied, including duplicates. PDF pages retain their order within each input; images appear left to right. PDF and image inputs cannot be mixed. The destination must not already exist or refer to an input: `combine` never overwrites it. Publication requires filesystem support for hard links; if it cannot publish without overwriting, the command fails.

### Images

Supported input suffixes are `.bmp`, `.gif`, `.jpeg`, `.jpg`, `.png`, `.tif`, `.tiff`, and `.webp` (case-insensitive), with a supported decoded image format. Output is lossless WebP or PNG; JPEG output is not supported. For an extensionless image output, `.webp` is appended by default, or `.png` or `.webp` is appended to match `--format`. An explicit suffix determines the format and must match `--format` when supplied. Collision and input-alias checks apply to the final filename. Lossless output preserves the decoded pixels; it cannot undo losses already present in a JPEG input.

The first frame of a GIF or other multi-frame image is used. EXIF orientation is applied before composition. Images are converted to RGBA, retain alpha, and are placed at native size, top-aligned, with transparent padding below shorter images. A border is opaque black, runs the full canvas height, and appears only between images. The output width is the sum of image widths plus `border × (number of inputs − 1)`; the height is the tallest image. Image metadata is not carried into the new image.

Image combining accepts at most 64 inputs, 40 million pixels per input, 64 million total input pixels, and 64 million canvas pixels. WebP output is additionally limited to 16,383 pixels in each dimension. High-depth `I`, `F`, and `I;16` image modes are rejected rather than reduced to RGBA. The requested encoder must be available.

### PDFs

PDF inputs require a `.pdf` output. Pages are copied without rasterization or text extraction and saved with lossless stream compression. The result is not necessarily smaller or byte-identical to its inputs. Page count and geometry are checked before publication.

Document metadata fields and XMP metadata must match across inputs; conflicting metadata or an XMP read failure causes rejection rather than silently dropping it. Encrypted, repaired, or empty PDFs are rejected, as are detected unsupported features such as forms, signatures, links, outlines, attachments, JavaScript and other actions, page labels, structural tags, and optional-content layers. Some other document-level features are also rejected when detected.

**Safety:** Combining is not sanitization and does not certify a PDF as safe to open. The checks do not guarantee detection of every dangerous or unsupported feature; treat unfamiliar inputs and the resulting PDF as untrusted.

---

## `tmd merge`: combine files into one document

Merges multiple files into a single Markdown document with a Table of Contents and `=== FILE: <name> ===` section separators. Non-Markdown inputs are converted first. Intermediate conversions share an isolated single temporary directory that is automatically cleaned up when the merge completes.

```bash
tmd merge input/ -o mega.md
tmd merge a.md b.pdf c.docx -o mega.md
tmd merge input/ --loc=outputs --output=mega.md
tmd merge input/ --recursive
tmd merge input/ -o mega.md --no-toc
tmd merge input/ -o mega.md --dedup
tmd merge input/ -o mega.md --page-separators
tmd merge input/ -o mega.md --no-convert
tmd merge input/ -o mega.md --budget 4000
tmd merge input/ -o mega.md --delta
```

| Flag | Default | Meaning |
|---|---|---|
| `SOURCE...` | (required) | One or more space-separated directories, files, or glob patterns |
| `-o, --output FILE` | `merged.md` | Output Markdown filename (default: `merged.md`) |
| `--loc DIR` | none | Output directory location (e.g. `--loc=outputs` or bare `--loc` for `.`) |
| `-r, --recursive` | off | Recurse into subdirectories |
| `--no-toc` | off | Skip the generated Table of Contents |
| `--dedup` | off | Remove exact duplicate lines (order preserved) |
| `--page-separators` | off | Mark supported page or slide boundaries in converted sources |
| `--keep-boilerplate` | off | Keep repeating page furniture in converted sources (headers, footers, page numbers) |
| `--no-convert` | off | Use raw file contents instead of converting first |
| `--encoding NAME` | `o200k_base` | tiktoken encoding for token counting |
| `--budget N` | off | Prune output to fit a hard token budget (see below) |
| `--delta` | off | Print a per-file token delta summary after merging |

Files are merged in sorted natural path order.

Output structure:

```markdown
# output — Merged Document

> Sources: 2 files · Total tokens: 1,588

### Table of Contents
- notes.md
  - [Overview](#overview)
  - [Installation](#installation)
- guide.md
  - [Configuration](#configuration)

=== FILE: notes.md ===
<notes markdown contents>

=== FILE: guide.md ===
<guide markdown contents>
```

---

## `tmd ui`: local web UI

Launches the FastAPI backend and serves the web interface at `http://127.0.0.1:8642`. The browser opens automatically.

```bash
tmd ui
tmd ui --host 0.0.0.0    # expose on LAN
tmd ui --port 9000
tmd ui --no-browser      # don't auto-open the browser
```

| Flag | Default | Meaning |
|---|---|---|
| `--host` | `127.0.0.1` | Bind address |
| `--port` | `8642` | Port (auto-increments up to +20 if busy) |
| `--no-browser` | off | Skip auto-opening the browser |

### Static UI Resolution & Dev Mode
When `tmd ui` runs, it resolves the frontend interface in the following order:
1. **Bundled Static Assets**: Checks for pre-packaged `tmd_ui_static/` inside the installed package directory.
2. **Local Static Export**: Checks for `frontend/out/` in your workspace. If found, `tmd ui` serves both the API and UI directly on `http://127.0.0.1:8642`.
3. **Frontend Not Built Warning**: If neither static folder is built, navigating to `http://127.0.0.1:8642` displays instructions on how to build the frontend (`cd frontend && pnpm run build`; npm and yarn work too).

To build the static UI for single-process hosting on `http://127.0.0.1:8642`, run:
```bash
cd frontend && npm install && npm run build
```

The REST API is available at `http://127.0.0.1:8642/api` with interactive Swagger docs at `/docs`.

---

## Token budgeting

`--budget N` forces the output to fit within `N` tokens. Pruning executes via an escalating cascade that halts as soon as the token target is reached:

1. **Pass 1 (Boilerplate & Images)**: Removes copyright disclaimers, legal notices, and embedded markdown image links.
2. **Pass 1b (Duplicate Collapse)**: Detects near-duplicate paragraphs via simhash fingerprints and keeps only the first occurrence, replacing later ones with a compact `(repeated from §N)` marker. Headings, file separators, and short blocks are immune.
3. **Pass 2 (Gentle TextRank)**: Uses TextRank graph summarization to reduce sentences in low-density sections.
4. **Pass 3 (Medium TextRank)**: Applies heavier sentence-level extraction across all non-heading paragraphs.
5. **Pass 4 (Density-Ranked Section Drops)**: Computes information density (`unique_words / total_words`) per section and removes lowest-scoring sections while retaining structure.
6. **Pass 5 (Hard Truncation)**: Truncates remaining content from the end and appends a truncation marker with token metadata.

If the raw input already fits within `N` tokens, no pruning or stripping occurs.

Independent of the budget cascade, multi-page PDFs always get bare page numbers removed by cross-page fingerprinting; when a budget is set, the same fingerprinting also removes running headers, footers, and watermarks repeated across most pages. Pass `--keep-boilerplate` to disable both.

Example output:

```
[budget] 12,400 -> 4,000 tokens
  removed 3 blocks (-3,000 tokens)
  final: 4,000 tokens (fits budget)
```

---

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Success |
| `1` | One or more files failed to convert, or no files found |

---

## Supported formats

| Family | Formats |
|---|---|
| Documents | DOCX, PPTX, ODT, ODS, ODP, RTF |
| Spreadsheets | XLSX, CSV |
| E-books | PDF, EPUB, MOBI, XPS/OXPS, FB2, CBZ, AZW3, AZW4 |
| Email | EML, MSG |
| Subtitles | SRT, VTT |
| Plain text | TXT |
| LaTeX | TEX |
| Markdown | MD, MARKDOWN, MDX |
| Notebooks | IPYNB |
| Web | HTML, HTM |
| Structured data | JSON, XML, YAML, YML, TOML, INI, LOG |
| Archives | ZIP, TAR, GZ, TGZ, BZ2 |
| Repositories | Any directory via `tmd repo` |

Math equations are preserved as LaTeX from DOCX/PPTX (OMML) and ODT/ODS/ODP (MathML). PDF and image math is rasterized and is not extracted.

Not supported by design: KFX, DJVU, Apple iWork (PAGES/NUMBERS/KEY), legacy binary Office (DOC/XLS/PPT).

---

## Environment variables (web backend)

These only apply when running `tmd ui` or the backend directly.

| Variable | Default | Meaning |
|---|---|---|
| `TMD_HOST` | `127.0.0.1` | Bind address |
| `TMD_PORT` | `8642` | Port |
| `TMD_MAX_UPLOAD_MB` | `100` | Per-file upload size limit |
| `TMD_MAX_SESSION_MB` | `1000` | Total session size limit |
| `TMD_SESSION_TTL_HOURS` | `24` | Session expiry |
| `TMD_CORS_ORIGINS` | `http://localhost:3000,...` | Allowed CORS origins (comma-separated) |
| `TMD_UI_DIR` | auto | Path to built frontend static files |
| `TMD_ALLOW_LOCAL_PATHS` | `false` | Allow server-side file paths in API requests |
| `TMD_LOCAL_PATHS_ROOT` | cwd | Root for server-side path access when enabled |
| `TMD_LOG_LEVEL` | `info` | Logging level |

---

## Developer / Advanced Tools

These are advanced inspector and developer commands. They are hidden from `tmd --help` by default.

```bash
tmd delta input/ -o output/     # Inspect token reduction for pre-converted files
tmd lint                          # Quiet parallel check (Ruff + Prettier + ESLint)
tmd lint -v                       # Verbose linter output
tmd lint --fix                    # Auto-fix formatting and lint errors

tmd test                          # Run backend (pytest) + frontend (vitest) in parallel
tmd test -v                       # Verbose test output with stack traces
```

| Subcommand | Meaning |
|---|---|
| `tmd delta` | Post-hoc inspection tool that calculates token reduction for files already converted in an output folder. |
| `tmd lint` | Checks backend Python files (`ruff`) and frontend TypeScript/CSS files (`prettier` & `next lint`) in parallel. |
| `tmd test` | Runs backend pytest suite (with coverage) and frontend vitest suite (with coverage) in parallel and prints a unified summary table. |
