import socket
import ssl
import struct
import threading
import sys
import os
import json
import msvcrt
import time
from collections import deque

# Configuration
HOST = '127.0.0.1'
PORT = 65432
AUTH_TOKEN = "MySecretPass123"
PREFIX_KEY = b'\x02' # Ctrl + B

# Protocol
CMD_AUTH      = 0x00
CMD_DATA      = 0x01
CMD_RESIZE    = 0x02
CMD_NEW_TAB   = 0x03
CMD_CLOSE_TAB = 0x04
CMD_SYNC      = 0x05
CMD_SYNC_ACK  = 0x06
CMD_SYNC_FAIL = 0x07
CMD_LIST_TABS = 0x08

STDOUT_LOCK = threading.Lock()

class TerminalUI:
    def __init__(self):
        self.cols = 80
        self.rows = 24
        self.in_tui_mode = False
        
    def __enter__(self):
        os.system('') 
        sys.stdout.write("\033[?1049h") # Alt Buffer
        sys.stdout.write("\033[?1007l") # Disable Alternate Scroll
        sys.stdout.write("\033[?1000h") # Enable Mouse Tracking
        sys.stdout.write("\033[?25l")   # Hide Cursor
        sys.stdout.flush()
        
        self.update_layout(force=True, reset_cursor=True)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        sys.stdout.write("\033[r")      
        sys.stdout.write("\033[?1007h") 
        sys.stdout.write("\033[?1000l") 
        sys.stdout.write("\033[?1049l") 
        sys.stdout.write("\033[?25h")   
        sys.stdout.flush()

    def update_layout(self, force=False, reset_cursor=False, tui_mode=False):
        try:
            c, r = os.get_terminal_size()
        except:
            c, r = 80, 24

        # Check if size changed OR mode changed
        if not force and c == self.cols and r == self.rows and tui_mode == self.in_tui_mode:
            return False

        self.cols = c
        self.rows = r
        self.in_tui_mode = tui_mode
        
        with STDOUT_LOCK:
            if not reset_cursor:
                sys.stdout.write("\0337") # Save cursor

            # Define Scrolling Region
            # TUI Mode: Full Screen (1 to Rows)
            # Normal Mode: Reserve bottom line (1 to Rows-1)
            bottom_margin = self.rows if self.in_tui_mode else self.rows - 1
            sys.stdout.write(f"\033[1;{bottom_margin}r")
            
            if reset_cursor:
                sys.stdout.write("\033[H")
            else:
                sys.stdout.write("\0338") # Restore cursor
            
            sys.stdout.write("\033[?25h")
            sys.stdout.flush()
        return True

    def draw_status(self, active_tab, prefix_active, msg="", scroll_mode=False):
        # In TUI mode, only draw status if Prefix (Ctrl+B) is active
        if self.in_tui_mode and not prefix_active:
            return

        with STDOUT_LOCK:
            save_cursor = "\0337"
            move_bottom = f"\033[{self.rows};1H"
            
            if prefix_active:
                style = "\033[42;1;37m"
                mode_text = " COMMAND "
            elif scroll_mode:
                style = "\033[43;1;37m" 
                mode_text = " SCROLL "
            else:
                style = "\033[44;1;37m"
                mode_text = " NORMAL "

            status_line = f"{style}{mode_text}\033[0;44;37m [ Tab: {active_tab} ] {msg}\033[K\033[0m"
            restore_cursor = "\0338"
            
            sys.stdout.write(save_cursor + move_bottom + status_line + restore_cursor)
            sys.stdout.flush()

    def clear_status_area(self):
        """Clears the status line (used when exiting prefix mode inside TUI)"""
        with STDOUT_LOCK:
            sys.stdout.write("\0337")
            sys.stdout.write(f"\033[{self.rows};1H\033[K") # Move bottom, clear line
            sys.stdout.write("\0338")
            sys.stdout.flush()

    def render_scrollback(self, history, offset, partial_line=""):
        # Don't render scrollback history if we are in TUI mode (Vim controls screen)
        if self.in_tui_mode:
            return

        with STDOUT_LOCK:
            viewport_height = self.rows - 1
            buffer = ["\033[?25l\033[H"] # Hide cursor, Move to Top-Left

            total_len = len(history)
            
            if offset == 0:
                # LIVE MODE: Show as much history as fits, but don't force padding
                capacity = viewport_height - (1 if partial_line else 0)
                start = max(0, total_len - capacity)
                lines_to_print = list(history)[start:]
            else:
                # HISTORY MODE: Calculate exact slice
                end = total_len - offset + 1
                start = max(0, end - viewport_height)
                end = max(0, end)
                lines_to_print = list(history)[start:end]

            # 1. Print the history lines
            printed_count = 0
            for line in lines_to_print:
                clean = line.rstrip('\r\n')
                buffer.append(f"{clean}\033[K\n") 
                printed_count += 1
            
            if offset == 0:
                buffer.append(f"{partial_line}\033[K")
                buffer.append("\033[?25h") # Show Cursor
            else:
                # If scrolling history, fill remainder with blank lines 
                # to prevent old screen artifacts from showing below
                while printed_count < viewport_height:
                    buffer.append("\033[K\n")
                    printed_count += 1
                buffer.append("\033[?25l") # Hide Cursor

            sys.stdout.write("".join(buffer))
            sys.stdout.flush()

    def draw_tab_menu(self, available_tabs, active_tab, selected_index):
        with STDOUT_LOCK:
            # Clear Screen
            sys.stdout.write("\033[2J\033[H\033[?25l")
            
            # Draw Box
            width = 40
            height = len(available_tabs) + 4
            start_row = max(1, (self.rows - height) // 2)
            start_col = max(1, (self.cols - width) // 2)

            def print_at(r, c, txt, style=""):
                sys.stdout.write(f"\033[{r};{c}H{style}{txt}\033[0m")

            # Title
            print_at(start_row, start_col, f"╔{'═'*(width-2)}╗", "\033[1;37m")
            print_at(start_row+1, start_col, f"║{' Tab Manager ':^{width-2}}║", "\033[1;37m")
            print_at(start_row+2, start_col, f"╠{'═'*(width-2)}╣", "\033[1;37m")

            for i, tid in enumerate(available_tabs):
                row = start_row + 3 + i
                is_active = (tid == active_tab)
                is_selected = (i == selected_index)
                
                prefix = "*" if is_active else " "
                
                if is_selected:
                    line_style = "\033[47;30m" # White BG
                else:
                    line_style = "\033[0m"

                content = f" {prefix} Tab {tid:<5}"
                # Pad content
                content = f"{content:<{width-2}}"
                
                print_at(row, start_col, "║", "\033[1;37m")
                print_at(row, start_col+1, content, line_style)
                print_at(row, start_col+width-1, "║", "\033[1;37m")

            footer_row = start_row + 3 + len(available_tabs)
            print_at(footer_row, start_col, f"╚{'═'*(width-2)}╝", "\033[1;37m")
            
            help_txt = "Enter:Switch  x:Kill  q:Close"
            print_at(footer_row+1, start_col, f"{help_txt:^{width}}", "\033[0;37m")
            sys.stdout.flush()

class WTMaxClient:
    def __init__(self):
        self.sock = None
        self.active_tab = 1
        self.available_tabs = []
        self.running = True
        self.prefix_active = False
        self.tui = None
        
        self.local_history = deque(maxlen=2000)
        self.partial_line = ""
        self.scroll_offset = 0 
        self.in_tui_app = False # Tracks if we are inside Vim/Nano/etc
        self.incoming_buffer = b""

    def pack(self, cmd, tid, payload=b""):
        if isinstance(payload, str): payload = payload.encode('utf-8')
        return struct.pack('!BII', cmd, tid, len(payload)) + payload

    def connect(self):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock = ctx.wrap_socket(raw, server_hostname=HOST)
        self.sock.settimeout(None)
        self.sock.connect((HOST, PORT))
        self.sock.sendall(self.pack(CMD_AUTH, 0, AUTH_TOKEN))
        self.sock.sendall(self.pack(CMD_SYNC, 0, json.dumps([self.active_tab])))
        
        # Initial Resize
        self.send_resize()

    def send_resize(self):
        """Sends the appropriate size to server based on TUI mode"""
        if self.sock and self.tui:
            # If in TUI app, give full height. If Shell, reserve 1 row for status.
            h = self.tui.rows if self.in_tui_app else self.tui.rows - 1
            w = self.tui.cols
            try:
                self.sock.sendall(self.pack(CMD_RESIZE, self.active_tab, struct.pack('!HH', h, w)))
            except: pass

    def switch_tab(self, new_id):
        if new_id == 0: new_id = 10
        self.active_tab = new_id
        
        self.local_history.clear()
        self.partial_line = ""
        self.scroll_offset = 0
        self.in_tui_app = False
        
        with STDOUT_LOCK:
            sys.stdout.write("\033[2J") # Clear
            sys.stdout.write(f"\033[1;{self.tui.rows-1}r") # Region
            sys.stdout.write("\033[H")  # Home
            sys.stdout.flush()

        self.tui.draw_status(new_id, False, "Live")
        self.sock.sendall(self.pack(CMD_SYNC, 0, json.dumps([new_id])))
        self.sock.sendall(self.pack(CMD_RESIZE, new_id, struct.pack('!HH', self.tui.rows - 1, self.tui.cols)))

    def kill_tab_request(self, tid):
        self.sock.sendall(self.pack(CMD_CLOSE_TAB, tid))
        # Wait a moment for server broadcast
        time.sleep(0.1)
        # If we killed active tab, switch to nearest
        if tid == self.active_tab:
            # Find a fallback
            fallback = 1
            if self.available_tabs:
                fallback = self.available_tabs[0]
            self.switch_tab(fallback)

    def process_incoming_data(self, data):
        # 0. Handle Fragmentation
        # Combine with leftover bytes from previous packet
        if self.incoming_buffer:
            data = self.incoming_buffer + data
            self.incoming_buffer = b""

        # Check if data ends with a partial escape code. 
        # Common partials: \x1b, \x1b[, \x1b[? 
        # If so, slice it off and save for next time.
        # This prevents breaking a code like \x1b[?1049h in half.
        if data.endswith(b'\x1b'):
            self.incoming_buffer = data[-1:]
            data = data[:-1]
        elif data.endswith(b'\x1b['):
            self.incoming_buffer = data[-2:]
            data = data[:-2]
        elif len(data) >= 3 and data[-3:] == b'\x1b[?':
            self.incoming_buffer = data[-3:]
            data = data[:-3]
        # (You can add more logic here for longer incomplete sequences if needed)

        if not data: return # Nothing left to process

        # 1. Detect TUI Mode Switching
        if b'\x1b[?1049h' in data:
            self.in_tui_app = True
            data = data.replace(b'\x1b[?1049h', b'')
            self.tui.update_layout(force=True, reset_cursor=False, tui_mode=True)
            self.send_resize() 

        elif b'\x1b[?1049l' in data:
            self.in_tui_app = False
            
            parts = data.split(b'\x1b[?1049l', 1)
            data = parts[1] if len(parts) > 1 else b""

            # Strip Mouse Disable commands
            data = data.replace(b'\x1b[?1000l', b'')
            data = data.replace(b'\x1b[?1002l', b'') 

            self.tui.update_layout(force=True, reset_cursor=False, tui_mode=False)
            self.send_resize()
            
            with STDOUT_LOCK:
                # Clear Screen + Home + ENABLE MOUSE + RESET COLORS
                sys.stdout.write("\033[2J\033[H\033[?1000h\033[0m") 
                sys.stdout.flush()

            self.tui.render_scrollback(self.local_history, self.scroll_offset, self.partial_line)
            self.tui.draw_status(self.active_tab, False, "Live")

        # 2. History & Text Processing
        if not self.in_tui_app:
            try:
                text = data.decode('utf-8', errors='ignore')
                # Filter out escape codes better so they don't clutter history
                if '\x1b' not in text: 
                    parts = text.split('\n')
                    if len(parts) == 1:
                        self.partial_line += parts[0]
                    else:
                        if self.partial_line:
                            self.local_history.append(self.partial_line + parts[0])
                            self.partial_line = ""
                        else:
                            self.local_history.append(parts[0])
                        
                        for l in parts[1:-1]:
                            self.local_history.append(l)
                        
                        self.partial_line = parts[-1]
            except: pass

        # 3. Output handling
        if self.scroll_offset == 0:
            with STDOUT_LOCK:
                sys.stdout.buffer.write(data)
                sys.stdout.buffer.flush()
            
            if not self.in_tui_app and b'\x1b[2J' in data:
                 self.tui.draw_status(self.active_tab, self.prefix_active, "Live")

    def network_loop(self):
        while self.running:
            try:
                header = self.sock.recv(9)
                if not header: break
                cmd, tid, length = struct.unpack('!BII', header)
                
                payload = b""
                while len(payload) < length:
                    chunk = self.sock.recv(length - len(payload))
                    if not chunk: break
                    payload += chunk
                
                if cmd == CMD_DATA and tid == self.active_tab:
                    self.process_incoming_data(payload)
                elif cmd == CMD_LIST_TABS:
                    try:
                        self.available_tabs = json.loads(payload.decode('utf-8'))
                        self.available_tabs.sort()
                    except: pass
            except:
                break
        self.running = False

    def handle_scroll(self, direction):
        # Disable client-side history scrolling if in TUI app
        if self.in_tui_app: return

        if not self.local_history and not self.partial_line: return

        prev_offset = self.scroll_offset
        viewport_height = self.tui.rows - 1
        total_history = len(self.local_history)

        if direction == -1: # Up
            self.scroll_offset += 1
            max_scroll = max(0, total_history - viewport_height + 1)
            if self.scroll_offset > max_scroll: 
                self.scroll_offset = max_scroll
                
        else: # Down
            self.scroll_offset -= 1
            if self.scroll_offset < 0: self.scroll_offset = 0

        if prev_offset != self.scroll_offset:
            self.tui.render_scrollback(self.local_history, self.scroll_offset, self.partial_line)
            
            if self.scroll_offset > 0:
                self.tui.draw_status(self.active_tab, False, f"History (-{self.scroll_offset})", scroll_mode=True)
            else:
                self.tui.draw_status(self.active_tab, False, "Live")

    def run_tab_manager(self):
        """Runs the Tab Management UI Loop"""
        selected_index = 0
        if self.active_tab in self.available_tabs:
            selected_index = self.available_tabs.index(self.active_tab)

        while True:
            # Refresh List in case of bg updates (optional, logic simplifies by using current state)
            if not self.available_tabs: self.available_tabs = [self.active_tab]
            
            if selected_index >= len(self.available_tabs):
                selected_index = len(self.available_tabs) - 1

            self.tui.draw_tab_menu(self.available_tabs, self.active_tab, selected_index)

            ch = msvcrt.getch()
            
            # Nav
            if ch == b'\xe0': # Arrow keys
                ch = msvcrt.getch()
                if ch == b'H': # Up
                    selected_index = max(0, selected_index - 1)
                elif ch == b'P': # Down
                    selected_index = min(len(self.available_tabs) - 1, selected_index + 1)
            elif ch == b'j':
                selected_index = min(len(self.available_tabs) - 1, selected_index + 1)
            elif ch == b'k':
                selected_index = max(0, selected_index - 1)
            
            # Actions
            elif ch == b'\r': # Enter
                target = self.available_tabs[selected_index]
                if target != self.active_tab:
                    self.switch_tab(target)
                break
            
            elif ch == b'x': # Kill Selected
                target = self.available_tabs[selected_index]
                self.kill_tab_request(target)
                # List will update async, but let's manually adjust index to feel responsive
                if len(self.available_tabs) > 1:
                    # Don't break, refresh UI
                    time.sleep(0.1) 
                    continue
                else:
                    # Last tab killed? 
                    break

            elif ch == b'q' or ch == b'\x1b': # Quit Menu
                break

        # Restore Screen
        with STDOUT_LOCK:
             sys.stdout.write("\033[2J\033[H")
        
        self.tui.update_layout(force=True, reset_cursor=True, tui_mode=self.in_tui_app)
        if not self.in_tui_app:
            self.tui.render_scrollback(self.local_history, self.scroll_offset, self.partial_line)
        self.send_resize()
        self.tui.draw_status(self.active_tab, False, "Live")


    def run(self):
        with TerminalUI() as tui:
            self.tui = tui
            self.tui.draw_status(self.active_tab, False, "Connecting...")
            
            try:
                self.connect()
            except: return

            threading.Thread(target=self.network_loop, daemon=True).start()
            
            time.sleep(0.25)
            self.tui.draw_status(self.active_tab, False, "Connected. Ctrl+B for commands.")

            last_resize_check = time.time()

            while self.running:
                # Resize Handling
                if time.time() - last_resize_check > 0.5:
                    # Pass current TUI mode state to update_layout
                    if self.tui.update_layout(reset_cursor=True, tui_mode=self.in_tui_app):
                        self.send_resize()
                        if not self.in_tui_app:
                            self.tui.render_scrollback(self.local_history, self.scroll_offset, self.partial_line)
                            
                            msg = "Live"
                            if self.prefix_active: msg = "(c)reate (d)etach (t)abs (x)kill"
                            elif self.scroll_offset > 0: msg = f"History (-{self.scroll_offset})"
                            self.tui.draw_status(self.active_tab, self.prefix_active, msg, scroll_mode=(self.scroll_offset > 0))

                    last_resize_check = time.time()

                # Input Handling
                if msvcrt.kbhit():
                    char = msvcrt.getch()

                    if char == b'\x1b':
                        if msvcrt.kbhit():
                            c2 = msvcrt.getch()
                            if c2 == b'[':
                                if msvcrt.kbhit():
                                    c3 = msvcrt.getch()
                                    if c3 == b'M':
                                        # Mouse Event
                                        try:
                                            btn_val = ord(msvcrt.getch())
                                            x_val = ord(msvcrt.getch())
                                            y_val = ord(msvcrt.getch())
                                            
                                            # Mouse Logic
                                            if self.in_tui_app:
                                                # TUI Mode: Send mouse sequence to server/app
                                                # Xterm Mouse Encoding: \033[M + byte(btn) + byte(x) + byte(y)
                                                mouse_seq = b'\x1b[M' + bytes([btn_val, x_val, y_val])
                                                self.sock.sendall(self.pack(CMD_DATA, self.active_tab, mouse_seq))
                                            else:
                                                # Normal Mode: Handle local scrolling
                                                # Check button 0x60 (Wheel Up) / 0x61 (Wheel Down) offset by 32
                                                if btn_val == 0x60: self.handle_scroll(-1)
                                                elif btn_val == 0x61: self.handle_scroll(1)
                                        except: pass
                                        continue
                                    else:
                                        self.sock.sendall(self.pack(CMD_DATA, self.active_tab, b'\x1b[' + c3))
                                        continue
                                else:
                                    self.sock.sendall(self.pack(CMD_DATA, self.active_tab, b'\x1b['))
                                    continue
                            else:
                                self.sock.sendall(self.pack(CMD_DATA, self.active_tab, b'\x1b' + c2))
                                continue

                    if self.scroll_offset > 0 and not self.in_tui_app:
                        self.scroll_offset = 0
                        self.tui.render_scrollback(self.local_history, 0, self.partial_line)
                        self.tui.draw_status(self.active_tab, False, "Live")
                    
                    if self.prefix_active:
                        self.prefix_active = False 

                        # Exiting prefix mode
                        if self.in_tui_app:
                            self.tui.clear_status_area()
                            # Trigger resize to force TUI app redraw of bottom line
                            self.send_resize()
                        else:
                            msg = "Live"
                            if self.scroll_offset > 0:
                                msg = f"History (-{self.scroll_offset})"
                            self.tui.draw_status(self.active_tab, False, msg, scroll_mode=(self.scroll_offset > 0))

                        if char == b'd':
                            self.running = False
                            break
                        elif char == b'c':
                            self.sock.sendall(self.pack(CMD_NEW_TAB, 0))
                        elif char == b'x':
                            # Quick Kill Active Tab
                            self.kill_tab_request(self.active_tab)
                        elif char == b't':
                            # Open Tab Manager
                            self.run_tab_manager()
                        elif char.isdigit():
                            self.switch_tab(int(char))
                        continue

                    if char == PREFIX_KEY:
                        self.prefix_active = True
                        self.tui.draw_status(self.active_tab, True, "(c)reate (d)etach (t)abs (x)kill")
                        continue

                    if char in (b'\x00', b'\xe0'):
                        ext = msvcrt.getch()
                        maps = {b'H': b'\x1b[A', b'P': b'\x1b[B', b'M': b'\x1b[C', b'K': b'\x1b[D'}
                        if ext in maps:
                            self.sock.sendall(self.pack(CMD_DATA, self.active_tab, maps[ext]))
                    else:
                        if char == b'\r': char = b'\r'
                        self.sock.sendall(self.pack(CMD_DATA, self.active_tab, char))

                time.sleep(0.001)

if __name__ == "__main__":
    WTMaxClient().run()