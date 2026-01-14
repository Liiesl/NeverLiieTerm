from collections import deque

class ClientState:
    def __init__(self):
        self.active_tab = 1
        self.available_tabs = []
        self.local_history = deque(maxlen=2000)
        self.partial_line = ""
        self.scroll_offset = 0
        self.in_tui_app = False
        self.running = True
        self.prefix_active = False
