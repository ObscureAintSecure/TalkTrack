# TalkTrack - CLAUDE.md

## Project Rules

Topic-specific rules are in `.claude/rules/`. `ways-of-working.md` is always loaded; the others are loaded on demand by topic.

@./.claude/rules/ways-of-working.md

- [audio-pipeline.md](.claude/rules/audio-pipeline.md) — AudioStream callback order, mute/gain scoping, MainWindow→capture access pattern.
- [per-app-audio-capture.md](.claude/rules/per-app-audio-capture.md) — Windows 11 process-loopback COM invariants (IAgileObject, device path, ctypes arg passing, generator caching gotcha).
- [ui-patterns.md](.claude/rules/ui-patterns.md) — CollapsibleSection, left-panel conventions, DAW meter fill direction, peak-sample bar semantics, Qt QSS gotchas, Catppuccin palette.
- [packaging-and-launch.md](.claude/rules/packaging-and-launch.md) — uv-first `.venv` install, CPU/CUDA torch extras, dep version caps, taskbar-icon-via-Start-Menu-shortcut (no exe), uv-on-Windows cache gotcha.
- [transcription-pipeline.md](.claude/rules/transcription-pipeline.md) — worker session binding, serial job queue, shutdown handling, model caches, SimpleDiarizer invariants.
- [ai-providers.md](.claude/rules/ai-providers.md) — provider config keys, context limits, per-SDK timeout conventions, shared embed cache, error surfacing.

## Project Overview

TalkTrack is a Windows desktop application that records, transcribes, and diarizes audio from calls (Teams, Zoom, etc.). It is a modern clone of Evaer for Teams with AI-powered transcription and speaker identification.

## Tech Stack

- **GUI:** PyQt6
- **Audio Capture:** sounddevice + WASAPI, comtypes (Win11 per-process capture)
- **Audio Session Enumeration:** pycaw (Windows Core Audio API)
- **Transcription:** faster-whisper (local OpenAI Whisper, no internet needed); optional OpenVINO GenAI to run Whisper on an Intel GPU
- **Speaker Diarization:** pyannote.audio 4.0 (requires free HuggingFace token)
- **Deep Learning:** torch, torchaudio
- **Audio Processing:** scipy, pydub, soundfile, numpy
- **Process Detection:** psutil (for known audio app enumeration)
- **NLP/Embeddings:** transformers, sentence-transformers (pyannote dependencies)
- **Windows Integration:** pywin32, comtypes

## Project Structure

```
TalkTrack/
  main.py                              # Entry point, QApplication setup
  LICENSE                              # MIT
  .github/workflows/ci.yml             # CI: install + import smoke + suite + uv lock (windows-latest)
  start.bat                            # Launcher (uv-first, .venv isolation, falls back to pip)
  start_debug.bat                      # Debug launcher with console output
  requirements.txt                     # Dependencies
  app/
    main_window.py                     # Main window + orchestration
    version.py                         # The app version (semver); pyproject.toml and uv.lock must match (#170)
    whats_new.py                       # Numbered notes for the "What's new" dialog, each with its version (#169)
    audio/
      __init__.py                      # Package init
      segment_player.py               # Audio clip playback for transcript segments
    recording/
      audio_capture.py                 # AudioStream, DualAudioCapture (legacy + per-app modes)
      chunk_writer.py                  # ChunkWriter: streams capture audio to disk (#32)
      process_audio_capture.py         # ProcessCaptureStream, ProcessAudioCapture (Win11 per-PID)
      meeting_end.py                   # Meeting apps' microphone use (ConsentStore) -> "meeting ended?" prompt
      recorder.py                      # State machine, session management
    transcription/
      transcriber.py                   # Whisper worker + dataclasses
      openvino_whisper.py              # Whisper on an Intel GPU via OpenVINO GenAI (#131)
      live_transcriber.py              # Transcribe while recording, from the track files (#139)
      diarizer.py                      # Speaker diarization (pyannote)
      chunk_embeddings.py              # One embedding pass per chunk, not per speaker (#133)
      voice_profiles.py                # Recognise named speakers across recordings (#128)
      openvino_embeddings.py           # Speaker-embedding network on an Intel GPU (#135)
    ai/
      __init__.py                      # Package init
      provider.py                      # AIProvider base class
      claude_provider.py               # Claude API implementation
      openai_provider.py               # OpenAI API implementation
      grok_provider.py                 # Grok (xAI) via OpenAI-compatible API
      gemini_provider.py               # Google Gemini API implementation
      mistral_provider.py              # Mistral AI API implementation
      groq_provider.py                 # Groq (groq.com) API implementation
      local_provider.py                # Local model (llama-cpp-python)
      provider_factory.py              # Factory for configured provider
      summarizer.py                    # Meeting summary + action items
      search_index.py                  # Transcript search + embeddings
      chat.py                          # Chat context builder
    ui/
      source_selector.py              # Mic dropdown + per-app picker (Win11) or legacy loopback (Win10)
      recording_controls.py           # Record/Pause/Stop buttons + timer
      recording_header.py             # Recording info display with rename
      segment_widget.py               # Interactive transcript segment row
      settings_dialog.py              # Settings dialog with tabs
      speaker_name_panel.py           # Collapsible speaker name mapping panel
      speaker_name_suggestions.py     # Names used in other recordings, for the panel's autocomplete
      status_panel.py                 # System status dialog (dependency health checks)
      transcript_viewer.py            # Display + export transcripts (with interactive segments)
      notes_panel.py                  # Call notes with timestamps
      recordings_list.py              # Past recordings browser
      level_meter.py                   # Real-time audio level meters
      waveform_display.py             # Live waveform visualization
      transcript_search_bar.py        # Find/replace for transcripts
      search_bar.py                    # Recordings search bar
      summary_panel.py                 # AI meeting summary display
      action_items_panel.py            # AI action items display
      chat_panel.py                    # Chat with transcript panel
      about_dialog.py                  # About dialog with donation link
      whats_new_dialog.py              # What's new after an update (Help > What's New)
      voice_profiles_dialog.py         # List/delete saved voice profiles
    utils/
      audio_devices.py                # Device enumeration (sounddevice)
      audio_session_monitor.py        # Per-app audio session enumeration (pycaw)
      config.py                       # JSON config management
      credentials.py                  # API keys/tokens in Credential Manager or DPAPI-encrypted (#116)
      dependency_checker.py           # System health checks for status panel
      platform_info.py                # Windows version detection
      wav_prune.py                    # Plans/applies removal of WAVs superseded by MP3s
  tests/
    test_platform_info.py             # Windows version detection tests
    test_audio_session_monitor.py     # Audio session enumeration tests
    test_process_audio_capture.py     # Mixer and capture stream tests
    test_chunk_writer.py              # Streaming disk writer tests
    test_dual_audio_capture.py        # Per-app mode integration tests
    test_dependency_checker.py        # Dependency checker tests
    test_transcriber.py               # TranscriptSegment/TranscriptResult tests
    test_openvino_whisper.py          # Intel GPU backend: VAD batching, time mapping, pipeline cache
    test_live_transcriber.py          # Live transcription: track reading, settled batches, worker (#139)
    test_live_transcription_window.py # MainWindow start/stop/queue/fallback for live transcription
    test_segment_player.py            # Audio clip playback tests
    test_recording_header.py          # RecordingHeader helper tests
    test_speaker_name_panel.py        # SpeakerNamePanel helper tests
    test_speaker_name_suggestions.py  # Speaker name autocomplete: ranking, accent-free matching
    test_segment_widget.py            # SegmentWidget helper tests
    test_speaker_reassign.py          # Per-line speaker reassignment: segment, viewer, MainWindow (#162)
    test_speaker_bulk_assign.py       # Multi-line selection and bulk speaker assignment (#167)
    test_level_meter.py                # Audio level meter tests
    test_waveform_display.py           # Waveform ring buffer tests
    test_edit_history.py               # Undo/redo history tests
    test_transcript_search_bar.py      # Find/replace logic tests
    test_ai_provider.py                # AI provider factory tests
    test_summarizer.py                 # Summary prompt builder tests
    test_search_index.py               # Transcript search tests
    test_chat.py                       # Chat context builder tests
    test_wav_prune.py                  # WAV-superseded-by-MP3 prune planning tests
    conftest.py                        # Fake Credential Manager for every test
    test_credentials.py                # Secret storage: both stores, migration, failed reads (#116)
    test_whats_new.py                  # What's new: which notes show, startup order, dialog result (#169)
    test_recorder.py                   # MP3 conversion + WAV replacement tests
    test_meeting_end.py                # Meeting-end detection from microphone use, MainWindow wiring
    test_recordings_salvage.py         # Crash-orphan salvage tests
    test_diarizer.py                   # Diarization device selection + CUDA OOM fallback tests
    test_chunk_embeddings.py           # Per-chunk embeddings equal pyannote's per-speaker loop
    test_voice_profiles.py             # Voice profile matching, training and store tests
    test_voice_profiles_integration.py # Voice profiles wired into worker, panel, MainWindow
    test_openvino_embeddings.py        # Embedding trunk on the Intel GPU + CPU fallback (#135)
    test_system_monitor_start.py       # Test Mic monitor construction regression (#79)
    test_transcript_preview.py         # Transcript shown while diarization runs (#134)
  resources/
    style.qss                          # Dark theme stylesheet (Catppuccin Mocha)
    talktrack.ico                      # App icon (multi-size: 16-256px)
    build_ico.py                       # Rebuild .ico from source PNGs
    generate_icon.py                   # Old programmatic icon generator (deprecated)
    favicon.ico                        # Favicon for web use
    TT_icon_*.png                      # Icon source files (32, 64, 128, 256, 512px)
    TT_logo_*.png                      # Logo files (655x200, 1300x400)
  scripts/
    find_call_audio_pid.py             # Diagnostic: which PID renders call audio
    prune_redundant_wavs.py            # One-time cleanup of pre-#60 duplicate WAVs
  docs/plans/                         # Design docs and implementation plans
  recordings/                         # Output directory
```

## Current Features

- Record / Pause / Resume / Stop controls with live timer
- **Per-app audio capture (Win11):** select specific apps (Teams, Chrome, etc.) to record
- **Legacy system audio capture:** WASAPI loopback for all system audio (Win10 or fallback)
- Dual audio capture: microphone (your voice) + system/app audio
- **Dual microphone support:** optionally use 2 mics simultaneously (e.g., desk mic + headset), mixed into one track
- Auto-transcribes after recording stops using Faster-Whisper
- **Intel GPU transcription (opt-in, Settings > Transcription > Compute Device):** runs Whisper on the integrated GPU through OpenVINO GenAI (installed on demand), several times faster than the CPU on Core Ultra laptops, and pyannote's speaker-embedding network with it (#135); falls back to the CPU when unavailable. Optionally transcribes while recording (#139, #158), so the transcript is ready seconds after Stop; works on CUDA GPUs too
- Speaker diarization with two modes:
  - Simple mode (no setup): labels "You" vs "Remote" based on mic vs system channels
  - Full diarization (pyannote.audio): identifies individual speakers
- **System Status Panel:** startup dependency health check (Help > System Status)
- **Interactive transcript viewer:** per-segment audio playback, inline text editing, speaker name mapping
- **Speaker naming:** assign friendly names to diarized speakers, saved per recording; typing suggests the names used in other recordings (any word, ignoring case and accents), so one person keeps one spelling. Each speaker ID is a link: clicking it scrolls the transcript to that speaker's next turn ("3/12"), so someone who barely spoke is easy to find
- **Per-line speaker fix:** right-click a transcript line > Assign Speaker to move it to another of the recording's speakers (or a new one); the detected speaker is kept as `original_speaker` for Revert. Ctrl+click (or Shift+click for a range) selects several lines, and the same menu then assigns them all at once. Disabled while pyannote is still labelling the shown transcript
- **Voice profiles (opt-in, Settings > Transcription):** names you give diarized speakers build local voice profiles; later recordings auto-fill known voices, flagged "recognized by voice" in the Speakers panel until edited. Manage/delete profiles from Settings
- **Recording header:** shows loaded recording info (name, date, duration, speakers) with rename
- Color-coded transcript with speaker labels and timestamps
- Export transcript to TXT, SRT (subtitles), or JSON with speaker names
- Call notes with timestamp insertion
- Browse and replay past recordings (with friendly names)
- Settings for model size, sample rate, output format (WAV/MP3 — MP3 **replaces** the WAVs rather than sitting beside them)
- Dark theme UI (Catppuccin Mocha palette)
- **Audio level meters:** real-time VU meters for mic and system audio during recording
- **Live waveform:** scrolling waveform visualization during recording
- **Transcript find/replace:** Ctrl+F search across all segments with regex support
- **Transcript undo/redo:** per-segment edit history with context menu
- **AI meeting summaries:** auto-generated after transcription (configurable provider), manual generate/regenerate
- **AI action items:** extracted tasks with assignees and deadlines, manual generate/regenerate
- **Notes in AI context:** user call notes included in AI summary and action item prompts
- **Per-provider AI settings:** API keys and models stored separately per provider with status indicator
- **Searchable history:** text and semantic search across all past recordings
- **Chat with transcript:** ask AI questions about the current recording
- **AI provider choice:** Claude, OpenAI, Grok, Gemini, Mistral, Groq, or local models via Settings > AI Assistant
- **Hidden devices filter:** hide unwanted audio devices (e.g., Voicemeeter) from dropdowns
- **Capture settings persistence:** remembers capture mode (per-app vs legacy) and selected apps
- **Min duration filter:** skip auto-transcription for short recordings (configurable in Settings)
- **Multi-select bulk delete:** select multiple recordings and delete at once (Ctrl/Shift+click)
- **Custom app icon:** Start Menu shortcut (offered on first run) targets the venv interpreter and carries the icon + AppUserModelID for a correct taskbar icon
- **About dialog:** version info and Buy Me a Coffee donation link
- **What's new (Help > What's New):** on the first start after an update, lists the notes added to `app/whats_new.py` since the last start (`general.whats_new_seen` holds the highest id seen). Shown after the other startup dialogs, never while recording or hidden to the tray; fresh installs see nothing. `general.whats_new_show` turns the automatic popup off
- **Meeting-end prompt (Settings > General, on by default):** while recording, watches which meeting apps (Teams, Zoom, Webex, Slack, browsers) hold the microphone; 20 s after they all let go, a stay-on-top dialog asks whether to stop, and stops on its own after 60 s without an answer
- **Silence auto-stop:** monitors system/app audio (not mic) for sustained silence, auto-stops recording after configurable duration (Settings > General)
- **Continue from here:** checkbox next to Play All — click any segment to start continuous playback from that point
- **Smart scroll during playback:** auto-scroll to playing segment is suppressed if user has manually scrolled away
- **Silent-capture warning:** per-app recordings that receive zero audio for 15s trigger a one-shot warning (Teams/Zoom opt out of process-loopback; suggests legacy mode)
- **Recovered recordings:** crash-orphaned recording dirs (audio but no metadata) are salvaged on startup as "Recovered" entries — never auto-deleted
- **Transcription queue:** back-to-back recordings queue for transcription instead of being dropped; jobs run serially with the session bound at start
- **Notes autosave:** switching recordings saves the previous recording's notes before loading the new ones

## Architecture Notes

### Audio Capture (Two Modes)

**Per-App Mode (Win11 only):**
- `ProcessCaptureStream`: Captures audio from a single process by PID using Win11 `ActivateAudioInterfaceAsync` COM API
- `ProcessAudioCapture`: Manages multiple ProcessCaptureStreams, mixes output in real-time
- PIDs are locked at `start()` — no live add/remove during a recording
- Uses `PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE` to capture process + children

**Legacy Mode (Win10/fallback):**
- `AudioStream`: Single-device capture wrapper around sounddevice
- WASAPI loopback captures all system audio

**Common:**
- `DualAudioCapture`: Orchestrates mic + system audio, accepts either mode via `capture_mode` param
- Output files per recording: mic_audio.wav, system_audio.wav, combined_audio.wav

### Audio Session Monitoring
- `audio_session_monitor.py` uses pycaw + psutil to enumerate audio apps
- Two sources: pycaw (apps with active audio sessions) + psutil (known audio apps like Teams/Zoom even when not in a call)
- Groups by display name (deduplicates multi-process apps like Zoom)
- Returns `{"pids": [int], "name": str, "process_name": str, "active": bool}`
- Auto-refreshes every 3 seconds in the UI

### Recording Pipeline
- State machine: IDLE -> RECORDING -> PAUSED <-> RECORDING -> STOPPING -> IDLE
- Each recording gets timestamped directory with audio files + metadata.json
- Metadata includes capture_mode and app_pids
- Transcription/diarization runs in separate QThread workers

### System Status Panel
- `DependencyChecker` runs health checks: mic, WASAPI, GPU/CUDA, Intel GPU (only when selected), Whisper model, HF token, pyannote, FFmpeg, Windows version
- GPU check detects NVIDIA GPU via torch or nvidia-smi, warns if CUDA PyTorch not installed
- `SystemStatusDialog` shows results with actionable fix suggestions
- Auto-shows on startup if critical checks fail
- Accessible via Help > System Status
- Settings dialog shows inline GPU status when CUDA or Intel GPU is selected as compute device

### Transcript Enhancement Suite
- `SegmentWidget`: Interactive row per transcript segment — play button, timestamp, speaker label (clickable), editable text, edit indicator
- `SpeakerNamePanel`: Collapsible panel mapping speaker IDs (e.g., SPEAKER_00) to friendly names, with color swatches
- `RecordingHeader`: Shows loaded recording info with inline rename capability
- `SegmentPlayer`: Plays audio clips for individual segments using sounddevice, caches loaded audio
- Speaker names stored per recording in `speaker_names.json`, separate from `transcript.json`
- `TranscriptSegment.original_text` tracks pre-edit text for undo support
- Signal flow: SegmentWidget → TranscriptViewer → MainWindow (saves to disk)

### AI Provider System
- Pluggable provider abstraction: `AIProvider` base class with `complete()` and `embed()` methods
- Seven implementations: Claude, OpenAI, Grok (xAI), Gemini (Google), Mistral, Groq (groq.com), Local (llama-cpp-python)
- Factory pattern via `create_provider(config)` — returns configured provider or None
- AI SDK packages installed on-demand when user selects a provider (not bundled in requirements.txt)
- Ad-hoc installer prompts user before installing, shows progress in settings dialog
- All providers run in QThread workers to avoid UI blocking
- Per-provider settings: API keys and models stored in `provider_settings` dict, keyed by provider name
- API key status indicator in settings shows "API key configured (first4...last4)" or "No API key set"
- Settings tab for provider selection, API keys, and model configuration
- Auto-summarize after transcription (disableable in settings), with manual generate/regenerate buttons
- User call notes included in summary and action item AI prompts via `build_summary_prompt(segments, speaker_names, notes="")`
- Chat history persisted per recording as `chat_history.json`
- Search index uses text matching (no AI needed) or semantic embeddings

### Configuration
- Stored at ~/.talktrack/settings.json
- Audio settings: sample_rate, channels, capture_mode ("legacy" or "per_app"), selected_apps, hidden_devices, mic_count (1 or 2)
- Audio device selection is per-session (not persisted), but capture mode and selected apps are persisted
- Transcription settings: model size (tiny/base/small/medium/large-v3/large-v3-turbo), language, compute device (cpu/cuda/intel_gpu), min_duration, batch_size (1 = sequential; see transcription-pipeline rules before changing the default), live (transcribe while recording; GPU only — intel_gpu or cuda, default off)
- Diarization settings: enabled, hf_token, min/max_speakers, voice_profiles (default False: voice embeddings are biometric data)
- Voice profiles live in ~/.talktrack/voice_profiles.json (contributions per recording + speaker, see transcription-pipeline rules)
- AI settings: provider (none/claude/openai/grok/gemini/mistral/groq/local), provider_settings (per-provider api_key/model), auto_summarize
- General settings: min_recording_length, auto_record, silence_auto_stop, silence_duration
- **Secrets are never plain text in settings.json (#116).** `general.secret_store` picks `credential_manager` (default; entries `TalkTrack/hf_token`, `TalkTrack/ai:<provider>`, file holds `@credential-manager`) or `settings_file` (`dpapi:` blob, readable only by this Windows account on this PC). `Config` keeps the real values in memory, so readers use `config.get` as before; `app/utils/credentials.py` seals them on save and migrates plain text or the other store on load. A secret that cannot be read is written back untouched, never blanked. A new secret key needs an entry in `credentials.secret_paths`

### Data Files Per Recording
- summary.md: AI-generated meeting summary
- action_items.json: Extracted action items with assignees
- chat_history.json: Chat conversation history
- embeddings.npz: Cached segment embeddings for semantic search (auto-invalidated on edit)
- speaker_embeddings.json: pyannote centroid per diarized speaker (only with voice profiles on)
- voice_matches.json: names auto-filled from voice profiles, with their similarity

## Setup Instructions

### Basic Setup

Preferred: run `start.bat` (uv-first, creates an isolated `.venv`, never touches global Python; see [packaging-and-launch.md](.claude/rules/packaging-and-launch.md)). Plain-pip path still works:

```bash
pip install -r requirements.txt
python main.py
```

### For Full Speaker Diarization (Optional)
1. Get a free HuggingFace token at https://huggingface.co/settings/tokens
2. Accept the pyannote model terms at:
   - https://huggingface.co/pyannote/speaker-diarization-community-1
3. Enter your token in Settings > Transcription > HuggingFace Token

### Usage During a Teams Call
Start a Teams meeting normally, then click Record in TalkTrack.
- **Windows 11:** Select "Microsoft Teams" in the app picker to capture only Teams audio
- **Windows 10:** Captures all system audio via WASAPI loopback

## Running Tests

```bash
python -m pytest tests/ -v
```

## Coding Conventions

- Python with PyQt6 for all UI
- QThread workers for background processing (transcription, diarization)
- Signals/slots for inter-component communication
- Config stored as JSON, loaded via config.py utility
- Durable file writes (transcript, metadata, notes, config) go through `app/utils/atomic_io.py` (temp file + `os.replace`) — never bare `open(w)` for user data
- Dark theme by default (Catppuccin Mocha palette)
- All audio processing uses numpy arrays at 16000 Hz sample rate (speech-optimized)
- Tests use unittest with mock for hardware-dependent code

## Bash Command Style

When running shell commands:
- Avoid complex chained commands with `&&`, `||`, or pipes when possible
- Run simple, single-purpose commands sequentially instead

## Platform Workarounds

- **PyQt6 + PyTorch DLL conflict:** QApplication modifies Windows DLL search order, breaking torch's c10.dll loading in QThreads. Fixed by calling `os.add_dll_directory(torch/lib)` before QApplication init (in main.py).
- **torchcodec not available on Windows:** pyannote.audio 4.0 uses torchcodec for audio decoding, which requires FFmpeg DLLs. Workaround: pre-load audio via soundfile and pass as `{"waveform": tensor, "sample_rate": int}` dict to pyannote pipeline.
- **torchcodec warning suppression:** `warnings.filterwarnings("ignore", module=r"pyannote\.audio\.core\.io")` in main.py.
- **PyQt6 QListWidget truthiness:** Empty QListWidget evaluates as falsy in PyQt6. Always use `is None` / `is not None` checks, never `if widget:` / `if not widget:`.
- **WASAPI device index mismatch:** `sd.default.device[1]` returns DirectSound/MME index that doesn't match WASAPI device indices. `get_default_output()` matches by device name instead of index.
- **Microsoft Store Python AppUserModelID / taskbar icon:** Store-packaged Python's `pythonw` is an execution alias that overrides `SetCurrentProcessExplicitAppUserModelID` and can't be a shortcut target, so the taskbar shows the generic Python icon. Workaround: the app offers (on first run, or Help > Add to Start Menu via `app/utils/start_menu.py`) a Start Menu shortcut that targets the **venv** `pythonw` (`.venv\Scripts\pythonw.exe`, a real binary) and carries `talktrack.ico` + the `TalkTrack.TalkTrack.1` AppUserModelID. main.py sets the matching per-window AppUserModelID, so Windows resolves the shortcut's icon onto the taskbar. No PyInstaller/exe build needed.

## Known Limitations

- **Windows only:** Uses WASAPI and Windows COM APIs
- **Per-app capture requires Windows 11 Build 22000+**
