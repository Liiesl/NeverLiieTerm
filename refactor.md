To make this project "AI Compatible" (minimizing context token usage and reducing hallucinations), you should separate concerns based on **change frequency** and **functional domain**.

The goal is to ensure that if you ask an AI to "fix a rendering bug," you only need to upload the `renderer` file, not the socket handling or PTY logic.

Here is the recommended directory structure and modularization strategy.

### Recommended Directory Structure

```text
wtmux/
├── common/                  # SHARED: Rarely changes, strictly typed
│   ├── __init__.py
│   ├── protocol.py          # Packet packing/unpacking, OpCodes
│   └── config.py            # default HOST, PORT, AUTH_TOKEN
│
├── server/                  # SERVER SIDE
│   ├── __init__.py
│   ├── main.py              # Entry point, binds sockets, connection loop
│   ├── pty_manager.py       # The complex OS-specific process spawning (WinPty/Pty)
│   ├── session.py           # Handles individual client logic & state
│   └── storage.py           # Handles file persistence (history/meta)
│
└── client/                  # CLIENT SIDE
    ├── __init__.py
    ├── main.py              # Entry point, args, main loop
    ├── network.py           # Socket loop, input buffer processing
    ├── renderer.py          # All ANSI/TUI drawing logic (The "View")
    ├── state.py             # Holds tabs, history, active_id (The "Model")
    └── input_handler.py     # msvcrt/keyboard logic
```

---

### Module Breakdown & AI Strategy

Here is how you should split the code.

#### 1. `common/protocol.py`
**Content:** The `CMD_*` constants and the `pack`/`unpack` helper functions.
**Why:** This file is the "contract." You upload this along with almost any other file to give the AI context on how modules talk to each other.

```python
# common/protocol.py
import struct

CMD_AUTH      = 0x00
CMD_DATA      = 0x01
# ... other commands ...

def pack_msg(cmd, tid, payload=b""):
    if isinstance(payload, str): payload = payload.encode('utf-8')
    return struct.pack('!BII', cmd, tid, len(payload)) + payload

def unpack_header(buffer):
    # Logic to return cmd, tid, length from bytes
    pass
```

#### 2. `server/pty_manager.py`
**Content:** The `PtyInstance` class. It should contain *only* logic related to spawning processes, reading `os.read`, `winpty`, and detecting CWD.
**AI Workflow:** If you have issues with Windows resizing or processes dying, upload **only** this file. It doesn't need to know about TCP sockets or SSL.

#### 3. `server/storage.py`
**Content:** Logic for `ensure_storage`, `load_metadata`, saving history to `.dat` files.
**AI Workflow:** If you want to change how history is saved (e.g., switch from files to SQLite), upload **only** this file.

#### 4. `client/renderer.py`
**Content:** The `TerminalUI` class. All `sys.stdout.write` calls, ANSI codes, and the `draw_tab_menu` function.
**AI Workflow:** This is usually the messiest part. If the status bar flickers or colors are wrong, upload this. It requires no knowledge of networking.

#### 5. `client/state.py`
**Content:** A clean data class to hold the client's view of the world.
**Why:** Decouples networking from rendering.

```python
# client/state.py
from collections import deque

class ClientState:
    def __init__(self):
        self.active_tab = 1
        self.available_tabs = []
        self.local_history = deque(maxlen=2000)
        self.scroll_offset = 0
        self.in_tui_app = False
```

### How to use this with AI (Prompt Engineering)

By modularizing, your prompts become highly specific.

**Scenario A: You want to add a feature to rename tabs.**
1.  **Context:** You need to change the Protocol, Server storage, and Client UI.
2.  **Upload:** `common/protocol.py`, `server/session.py`, `client/renderer.py`.
3.  **Prompt:** "I have uploaded the protocol, server session handler, and client renderer. Add a `CMD_RENAME_TAB` packet type and update the UI to allow pressing 'r' to rename."

**Scenario B: The text wrapping is broken on the client.**
1.  **Context:** This is purely a display issue.
2.  **Upload:** `client/renderer.py`.
3.  **Prompt:** "In the `render_scrollback` method, the text wraps incorrectly when resizing. Fix the logic." (The AI doesn't need to see the server code to fix this).

**Scenario C: Windows PTY isn't closing correctly.**
1.  **Context:** Server-side OS interaction.
2.  **Upload:** `server/pty_manager.py`.
3.  **Prompt:** "In `PtyInstance.kill`, the winpty process lingers. Fix the cleanup logic."

### Implementation Steps

1.  **Create the folders** defined in the structure above.
2.  **Move `common` code first.** Extract constants and pack functions.
3.  **Refactor Server:**
    *   Move `PtyInstance` to `pty_manager.py`. Remove `send_func` direct dependency; instead, have `PtyInstance` return data via a callback or queue.
    *   Move `Global` dicts into a `ServerState` class in `main.py` or `session.py`.
4.  **Refactor Client:**
    *   Move `TerminalUI` to `renderer.py`.
    *   Create `state.py`.
    *   In `network.py`, update `process_incoming_data` to modify `state` and call `renderer.draw(state)`.

This separation ensures that when you ask an AI for help, you aren't pasting 600 lines of mixed concerns, significantly increasing the quality of the AI's code generation.