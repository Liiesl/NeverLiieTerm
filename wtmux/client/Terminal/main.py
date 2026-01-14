import time
import threading
from .state import ClientState
from .renderer import TerminalUI
from .network import NetworkManager
from .input_handler import InputHandler

class TerminalClient:
    def __init__(self):
        self.state = ClientState()
        self.renderer = None
        self.network = NetworkManager(self.state, None)
        self.input_handler = None

    def run(self):
        with TerminalUI() as renderer:
            self.renderer = renderer
            self.network.renderer = renderer
            self.input_handler = InputHandler(self.state, renderer, self.network)
            
            renderer.draw_status(self.state.active_tab, False, "Connecting...")
            
            try:
                self.network.connect()
            except:
                return

            threading.Thread(target=self.network.network_loop, daemon=True).start()
            
            time.sleep(0.25)
            renderer.draw_status(self.state.active_tab, False, "Connected. Ctrl+B for commands.")

            last_resize_check = time.time()

            while self.state.running:
                # Check for terminal resize
                if time.time() - last_resize_check > 0.5:
                    if renderer.update_layout(reset_cursor=True, tui_mode=self.state.in_tui_app):
                        self.network.send_resize()
                        if not self.state.in_tui_app:
                            renderer.render_scrollback(self.state.local_history, self.state.scroll_offset, self.state.partial_line)
                            
                            msg = "Live"
                            if self.state.prefix_active:
                                msg = "(c)reate (d)etach (t)abs (x)kill"
                            elif self.state.scroll_offset > 0:
                                msg = f"History (-{self.state.scroll_offset})"
                            renderer.draw_status(self.state.active_tab, self.state.prefix_active, msg, scroll_mode=(self.state.scroll_offset > 0))

                    last_resize_check = time.time()

                self.input_handler.handle_input()
                time.sleep(0.001)

if __name__ == "__main__":
    TerminalClient().run()