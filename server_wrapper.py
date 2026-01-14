import sys
import threading
import time
from PIL import Image, ImageDraw
import pystray
from wtmux.server.main import Server

# --- 1. Redirect Output to File ---
class FileLogger:
    def __init__(self, filename):
        self.terminal = sys.stdout
        self.log = open(filename, "a", encoding='utf-8')

    def write(self, message):
        try:
            self.log.write(message)
            self.log.flush()
        except:
            pass
        try:
            self.terminal.write(message)
        except:
            pass

    def flush(self):
        self.log.flush()
        self.terminal.flush()

sys.stdout = FileLogger("server.log")
sys.stderr = sys.stdout

# --- 2. Tray Application ---
class TrayApp:
    def __init__(self):
        self.server = Server()
        self.server_thread = None
        self.icon = None

    def create_image(self, color):
        width = 64
        height = 64
        image = Image.new('RGB', (width, height), color)
        dc = ImageDraw.Draw(image)
        dc.rectangle((16, 16, 48, 48), fill="white")
        return image

    def start_server_thread(self):
        if self.server.running:
            return
        
        print(f"[{time.ctime()}] Starting Server...")
        self.server_thread = threading.Thread(target=self.server.start)
        self.server_thread.daemon = True
        self.server_thread.start()
        self.update_icon_state()

    def stop_server_thread(self):
        if not self.server.running:
            return

        print(f"[{time.ctime()}] Stopping Server...")
        self.server.stop()
        if self.server_thread:
            self.server_thread.join()
        print(f"[{time.ctime()}] Server Stopped.")
        self.update_icon_state()

    def update_icon_state(self):
        if self.icon:
            color = "green" if self.server.running else "red"
            self.icon.icon = self.create_image(color)

    def on_toggle(self, icon, item):
        if self.server.running:
            self.stop_server_thread()
        else:
            self.start_server_thread()

    def on_exit(self, icon, item):
        # 1. Stop the server logic
        self.stop_server_thread()
        
        # 2. Stop the tray icon loop
        # This breaks the loop in self.run() below
        icon.stop() 
        
        # REMOVED: sys.exit(0) 
        # We let the function return cleanly so pystray handles it gracefully.

    def run(self):
        initial_color = "red"
        image = self.create_image(initial_color)

        menu = pystray.Menu(
            pystray.MenuItem(
                text=lambda item: "Stop Server" if self.server.running else "Start Server",
                action=self.on_toggle
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Exit", self.on_exit)
        )

        self.icon = pystray.Icon("TermServer", image, "Terminal Server", menu)
        
        self.start_server_thread()
        
        # This blocks until icon.stop() is called
        self.icon.run()
        
        # Once icon.stop() is called, execution resumes here:
        print(f"[{time.ctime()}] Application Exiting.")
        sys.exit(0)

if __name__ == "__main__":
    TrayApp().run()