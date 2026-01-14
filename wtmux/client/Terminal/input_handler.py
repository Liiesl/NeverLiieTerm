import msvcrt
import time
from .renderer import STDOUT_LOCK
import sys

PREFIX_KEY = b'\x02'

class InputHandler:
    def __init__(self, state, renderer, network):
        self.state = state
        self.renderer = renderer
        self.network = network

    def handle_scroll(self, direction):
        if self.state.in_tui_app:
            return

        if not self.state.local_history and not self.state.partial_line:
            return

        prev_offset = self.state.scroll_offset
        viewport_height = self.renderer.rows - 1
        total_history = len(self.state.local_history)

        if direction == -1:
            self.state.scroll_offset += 1
            max_scroll = max(0, total_history - viewport_height + 1)
            if self.state.scroll_offset > max_scroll: 
                self.state.scroll_offset = max_scroll
                
        else:
            self.state.scroll_offset -= 1
            if self.state.scroll_offset < 0:
                self.state.scroll_offset = 0

        if prev_offset != self.state.scroll_offset:
            self.renderer.render_scrollback(self.state.local_history, self.state.scroll_offset, self.state.partial_line)
            
            if self.state.scroll_offset > 0:
                self.renderer.draw_status(self.state.active_tab, False, f"History (-{self.state.scroll_offset})", scroll_mode=True)
            else:
                self.renderer.draw_status(self.state.active_tab, False, "Live")

    def run_tab_manager(self):
        selected_index = 0
        if self.state.active_tab in self.state.available_tabs:
            selected_index = self.state.available_tabs.index(self.state.active_tab)

        while True:
            if not self.state.available_tabs:
                self.state.available_tabs = [self.state.active_tab]
            
            if selected_index >= len(self.state.available_tabs):
                selected_index = len(self.state.available_tabs) - 1

            self.renderer.draw_tab_menu(self.state.available_tabs, self.state.active_tab, selected_index)

            ch = msvcrt.getch()
            
            if ch == b'\xe0':
                ch = msvcrt.getch()
                if ch == b'H':
                    selected_index = max(0, selected_index - 1)
                elif ch == b'P':
                    selected_index = min(len(self.state.available_tabs) - 1, selected_index + 1)
            elif ch == b'j':
                selected_index = min(len(self.state.available_tabs) - 1, selected_index + 1)
            elif ch == b'k':
                selected_index = max(0, selected_index - 1)
            
            elif ch == b'\r':
                target = self.state.available_tabs[selected_index]
                # Always switch, even if ID is same. This forces a screen clear
                # and server sync, fixing display corruption.
                self.switch_tab(target)
                return
            
            elif ch == b'x':
                target = self.state.available_tabs[selected_index]
                self.kill_tab_request(target)
                if len(self.state.available_tabs) > 1:
                    time.sleep(0.1) 
                    continue
                else:
                    # Closing the menu implies we should refresh the current view
                    self.switch_tab(self.state.active_tab)
                    return

            elif ch == b'q' or ch == b'\x1b':
                break

        # Instead of raw write, use renderer to ensure double-buffer cache is cleared
        self.renderer.clear_screen()
        
        self.renderer.update_layout(force=True, reset_cursor=True, tui_mode=self.state.in_tui_app)
        if not self.state.in_tui_app:
            self.renderer.render_scrollback(self.state.local_history, self.state.scroll_offset, self.state.partial_line)
        self.network.send_resize()
        self.renderer.draw_status(self.state.active_tab, False, "Live")

    def switch_tab(self, new_id):
        if new_id == 0:
            new_id = 10
        self.state.active_tab = new_id
        
        self.state.local_history.clear()
        self.state.partial_line = ""
        self.state.scroll_offset = 0
        self.state.in_tui_app = False
        
        # Use renderer to clear screen and invalidate buffer cache
        self.renderer.clear_screen()

        self.renderer.draw_status(new_id, False, "Live")
        self.network.send_sync([new_id])
        self.network.send_resize()

    def kill_tab_request(self, tid):
        self.network.send_close_tab(tid)
        time.sleep(0.1)
        if tid == self.state.active_tab:
            fallback = 1
            if self.state.available_tabs:
                fallback = self.state.available_tabs[0]
            self.switch_tab(fallback)

    def handle_input(self):
        if not msvcrt.kbhit():
            return False

        char = msvcrt.getch()

        if char == b'\x1b':
            if msvcrt.kbhit():
                c2 = msvcrt.getch()
                if c2 == b'[':
                    if msvcrt.kbhit():
                        c3 = msvcrt.getch()
                        if c3 == b'M':
                            try:
                                btn_val = ord(msvcrt.getch())
                                x_val = ord(msvcrt.getch())
                                y_val = ord(msvcrt.getch())
                                
                                if self.state.in_tui_app:
                                    mouse_seq = b'\x1b[M' + bytes([btn_val, x_val, y_val])
                                    self.network.send_data(mouse_seq)
                                else:
                                    if btn_val == 0x60:
                                        self.handle_scroll(-1)
                                    elif btn_val == 0x61:
                                        self.handle_scroll(1)
                            except:
                                pass
                            return True
                        else:
                            self.network.send_data(b'\x1b[' + c3)
                            return True
                    else:
                        self.network.send_data(b'\x1b[')
                        return True
                else:
                    self.network.send_data(b'\x1b' + c2)
                    return True

        if self.state.scroll_offset > 0 and not self.state.in_tui_app:
            self.state.scroll_offset = 0
            self.renderer.render_scrollback(self.state.local_history, 0, self.state.partial_line)
            self.renderer.draw_status(self.state.active_tab, False, "Live")
        
        if self.state.prefix_active:
            self.state.prefix_active = False 

            if self.state.in_tui_app:
                self.renderer.clear_status_area()
                self.network.send_resize()
            else:
                msg = "Live"
                if self.state.scroll_offset > 0:
                    msg = f"History (-{self.state.scroll_offset})"
                self.renderer.draw_status(self.state.active_tab, False, msg, scroll_mode=(self.state.scroll_offset > 0))

            if char == b'd':
                self.state.running = False
            elif char == b'c':
                self.network.send_new_tab()
            elif char == b'x':
                self.kill_tab_request(self.state.active_tab)
            elif char == b't':
                self.run_tab_manager()
            elif char.isdigit():
                self.switch_tab(int(char))
            return True

        if char == PREFIX_KEY:
            self.state.prefix_active = True
            self.renderer.draw_status(self.state.active_tab, True, "(c)reate (d)etach (t)abs (x)kill")
            return True

        if char in (b'\x00', b'\xe0'):
            ext = msvcrt.getch()
            maps = {b'H': b'\x1b[A', b'P': b'\x1b[B', b'M': b'\x1b[C', b'K': b'\x1b[D'}
            if ext in maps:
                self.network.send_data(maps[ext])
        else:
            if char == b'\r':
                char = b'\r'
            self.network.send_data(char)

        return True