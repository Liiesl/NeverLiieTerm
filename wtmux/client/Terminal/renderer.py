import os
import sys
import threading

STDOUT_LOCK = threading.Lock()

class TerminalUI:
    def __init__(self):
        self.cols = 80
        self.rows = 24
        self.in_tui_mode = False
        self.cache_buffer = [] # Stores what is currently on screen for diffing
        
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
        
        # If size changed, cache is invalid
        self.invalidate_cache()
        
        with STDOUT_LOCK:
            if not reset_cursor:
                sys.stdout.write("\0337") # Save cursor

            # Define Scrolling Region
            bottom_margin = self.rows if self.in_tui_mode else self.rows - 1
            sys.stdout.write(f"\033[1;{bottom_margin}r")
            
            if reset_cursor:
                sys.stdout.write("\033[H")
            else:
                sys.stdout.write("\0338") # Restore cursor
            
            sys.stdout.write("\033[?25h")
            sys.stdout.flush()
        return True

    def invalidate_cache(self):
        """Forces the next render to redraw everything."""
        self.cache_buffer = []

    def clear_screen(self):
        """Clears screen and invalidates diff cache."""
        self.invalidate_cache()
        with STDOUT_LOCK:
            sys.stdout.write("\033[2J\033[H")
            sys.stdout.flush()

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
        with STDOUT_LOCK:
            sys.stdout.write("\0337")
            sys.stdout.write(f"\033[{self.rows};1H\033[K") 
            sys.stdout.write("\0338")
            sys.stdout.flush()

    def render_scrollback(self, history, offset, partial_line=""):
        if self.in_tui_mode:
            return

        viewport_height = self.rows - 1
        
        # Calculate what lines should be shown
        total_len = len(history)
        if offset == 0:
            capacity = viewport_height - (1 if partial_line else 0)
            start = max(0, total_len - capacity)
            lines_to_print = list(history)[start:]
            # Append partial line if it exists
            if partial_line:
                lines_to_print.append(partial_line)
        else:
            end = total_len - offset + 1
            start = max(0, end - viewport_height)
            end = max(0, end)
            lines_to_print = list(history)[start:end]

        # Pad with empty lines if history is shorter than viewport
        current_frame = []
        for line in lines_to_print:
            current_frame.append(line.rstrip('\r\n'))
        
        while len(current_frame) < viewport_height:
            current_frame.append("")

        # Perform Double Buffer Diff
        with STDOUT_LOCK:
            buffer_out = []
            
            # Hide cursor during redraw to prevent jumping
            buffer_out.append("\033[?25l")

            # Check if cache is valid (same size)
            if len(self.cache_buffer) != viewport_height:
                self.cache_buffer = [None] * viewport_height

            for i in range(viewport_height):
                new_line = current_frame[i]
                
                # Compare with cache
                if self.cache_buffer[i] != new_line:
                    # Move to absolute row (i+1)
                    # Write line and Clear to End of Line (\033[K)
                    buffer_out.append(f"\033[{i+1};1H{new_line}\033[K")
                    self.cache_buffer[i] = new_line

            # Cursor Handling:
            # If we are in "Live" mode (offset 0), we want the physical cursor 
            # to end up at the end of the last line.
            # If we didn't write the last line (because it was cached), 
            # the cursor might be hidden or elsewhere.
            if offset == 0:
                # Force move to the last active row to position cursor correctly
                last_idx = len(lines_to_print) - 1
                if last_idx >= 0:
                    # We blindly rewrite the last line if offset is 0 to ensure 
                    # cursor is placed at the end of the text.
                    # Alternatively, just move cursor: \033[{row};{len}H is hard with ANSI colors.
                    # Simplest fix: Force redraw of last line if offset == 0
                    
                    # NOTE: We handled diffing above. If the last line didn't change, 
                    # we didn't output it. Let's force it if it's the active line.
                    target_row = min(len(lines_to_print), viewport_height)
                    active_line = current_frame[target_row-1]
                    # We output it again just to move cursor to end
                    buffer_out.append(f"\033[{target_row};1H{active_line}\033[K")
                
                buffer_out.append("\033[?25h") # Show Cursor
            else:
                # In history mode, keep cursor hidden
                pass

            if buffer_out:
                sys.stdout.write("".join(buffer_out))
                sys.stdout.flush()

    def draw_tab_menu(self, available_tabs, active_tab, selected_index):
        # The menu covers the screen, so we invalidate the scrollback cache
        self.invalidate_cache()
        
        with STDOUT_LOCK:
            sys.stdout.write("\033[2J\033[H\033[?25l")
            
            width = 40
            height = len(available_tabs) + 4
            start_row = max(1, (self.rows - height) // 2)
            start_col = max(1, (self.cols - width) // 2)

            def print_at(r, c, txt, style=""):
                sys.stdout.write(f"\033[{r};{c}H{style}{txt}\033[0m")

            print_at(start_row, start_col, f"╔{'═'*(width-2)}╗", "\033[1;37m")
            print_at(start_row+1, start_col, f"║{' Tab Manager ':^{width-2}}║", "\033[1;37m")
            print_at(start_row+2, start_col, f"╠{'═'*(width-2)}╣", "\033[1;37m")

            for i, tid in enumerate(available_tabs):
                row = start_row + 3 + i
                is_active = (tid == active_tab)
                is_selected = (i == selected_index)
                
                prefix = "*" if is_active else " "
                
                if is_selected:
                    line_style = "\033[47;30m" 
                else:
                    line_style = "\033[0m"

                content = f" {prefix} Tab {tid:<5}"
                content = f"{content:<{width-2}}"
                
                print_at(row, start_col, "║", "\033[1;37m")
                print_at(row, start_col+1, content, line_style)
                print_at(row, start_col+width-1, "║", "\033[1;37m")

            footer_row = start_row + 3 + len(available_tabs)
            print_at(footer_row, start_col, f"╚{'═'*(width-2)}╝", "\033[1;37m")
            
            help_txt = "Enter:Switch  x:Kill  q:Close"
            print_at(footer_row+1, start_col, f"{help_txt:^{width}}", "\033[0;37m")
            sys.stdout.flush()