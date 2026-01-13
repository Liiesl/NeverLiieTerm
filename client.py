import sys
import os
import struct
import json
import traceback
import tempfile
import shutil

try:
    from CustomTitleBar import TabbedTitleBar, frameless_window # type: ignore
    import qtawesome
except ImportError as e:
    print(f"CRITICAL ERROR: {e}")
    sys.exit(1)

from PySide6.QtWidgets import QApplication, QMainWindow, QWidget, QVBoxLayout, QLabel
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtNetwork import QTcpSocket, QSslSocket
from PySide6.QtCore import QUrl, QObject, Slot, Signal, Qt, QTimer

HOST = '127.0.0.1'
PORT = 65432
AUTH_TOKEN = "MySecretPass123"
STATE_FILE = "session_state.json"

# Protocol Constants
CMD_AUTH      = 0x00
CMD_DATA      = 0x01
CMD_RESIZE    = 0x02
CMD_NEW_TAB   = 0x03
CMD_CLOSE_TAB = 0x04
CMD_SYNC      = 0x05
CMD_SYNC_ACK  = 0x06
CMD_SYNC_FAIL = 0x07

class TerminalBridge(QObject):
    dataSignal = Signal(str)

    def __init__(self, tab_id, socket_manager):
        super().__init__()
        self.tab_id = tab_id
        self.mgr = socket_manager

    @Slot(str)
    def send_input(self, text):
        self.mgr.send_packet(CMD_DATA, self.tab_id, text.encode('utf-8'))

    @Slot(int, int)
    def resize_term(self, cols, rows):
        payload = struct.pack('!HH', rows, cols)
        self.mgr.send_packet(CMD_RESIZE, self.tab_id, payload)

@frameless_window
class ModernClient(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setObjectName("MainWindow")
        self.resize(1000, 700)

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)

        self.title_bar = TabbedTitleBar(
            self, 
            manage_stack=True, 
            prevent_last_close=True,
            new_tab_button=True 
        )
        
        self.title_bar.tabCloseRequested.connect(self.on_tab_close_req)
        self.title_bar.newTabRequested.connect(self.request_new_tab)

        layout.addWidget(self.title_bar)
        layout.addWidget(self.title_bar.get_stacked_widget())

        self.placeholder = QLabel("Connecting to server...")
        self.placeholder.setAlignment(Qt.AlignCenter)
        self.placeholder.setStyleSheet("background: #1e1e1e; color: #888; font-size: 16px;")
        self.title_bar.add_tab("Home", self.placeholder)
        self.has_placeholder = True

        self.socket = QSslSocket(self)
        self.socket.setPeerVerifyMode(QSslSocket.VerifyNone)
        
        self.socket.sslErrors.connect(self.on_ssl_errors)
        self.socket.readyRead.connect(self.read_socket)
        self.socket.encrypted.connect(self.on_encrypted)
        self.socket.disconnected.connect(self.on_disconnected)
        self.socket.errorOccurred.connect(self.on_socket_error)

        # Tabs structure: { tab_id: { 'bridge': obj, 'view': obj, 'loaded': bool, 'buffer': [] } }
        self.tabs = {} 
        self.buffer = b""
        
        print(f"Connecting to {HOST}:{PORT}...")
        self.socket.connectToHostEncrypted(HOST, PORT)

    def on_ssl_errors(self, errors):
        self.socket.ignoreSslErrors()

    def on_encrypted(self):
        print("Connected via SSL. Authenticating...")
        self.send_packet(CMD_AUTH, 0, AUTH_TOKEN.encode('utf-8'))
        # Delay sync slightly to ensure Auth packet is processed first by server
        QTimer.singleShot(100, self.perform_sync)

    def on_socket_error(self):
        print(f"Socket Error: {self.socket.errorString()}")
        if self.has_placeholder:
            self.placeholder.setText(f"Connection Failed: {self.socket.errorString()}")

    def perform_sync(self):
        saved_ids = []
        if os.path.exists(STATE_FILE):
            try:
                with open(STATE_FILE, 'r') as f: 
                    saved_ids = json.load(f)
                    # Sanity check: ensure it's a list of ints
                    if not isinstance(saved_ids, list): saved_ids = []
                    saved_ids = [int(x) for x in saved_ids if isinstance(x, (int, str)) and str(x).isdigit()]
            except Exception as e:
                print(f"State file corrupt: {e}")
                saved_ids = []
        
        if saved_ids:
            print(f"Attempting restore: {saved_ids}")
            data = json.dumps(saved_ids).encode('utf-8')
            self.send_packet(CMD_SYNC, 0, data)
        else:
            self.request_new_tab()

    def send_packet(self, cmd, tab_id, payload):
        if self.socket.state() == QTcpSocket.ConnectedState:
            header = struct.pack('!BII', cmd, tab_id, len(payload))
            self.socket.write(header + payload)

    def request_new_tab(self):
        self.send_packet(CMD_NEW_TAB, 0, b"")

    def create_tab_ui(self, tab_id):
        if tab_id in self.tabs: return

        if self.has_placeholder:
            self.title_bar.remove_tab(0)
            self.has_placeholder = False

        browser = QWebEngineView()
        browser.setContextMenuPolicy(Qt.NoContextMenu)
        
        bridge = TerminalBridge(tab_id, self)
        channel = QWebChannel(browser.page())
        channel.registerObject("backend", bridge)
        browser.page().setWebChannel(channel)
        
        # Load local HTML
        html_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "terminal.html")
        browser.setUrl(QUrl.fromLocalFile(html_path))

        self.title_bar.add_tab(f"Term {tab_id}", browser)
        
        # Initialize tab state with buffering enabled
        self.tabs[tab_id] = {
            'bridge': bridge, 
            'view': browser, 
            'loaded': False, 
            'buffer': []
        }

        # Handle race condition: Data arriving before HTML loads
        def on_load_finished(ok):
            if not ok: return
            if tab_id in self.tabs:
                self.tabs[tab_id]['loaded'] = True
                # Flush buffer
                pending_data = self.tabs[tab_id]['buffer']
                if pending_data:
                    print(f"Flushing {len(pending_data)} buffered packets to Tab {tab_id}")
                    combined = "".join(pending_data)
                    self.tabs[tab_id]['bridge'].dataSignal.emit(combined)
                    self.tabs[tab_id]['buffer'] = []

        browser.loadFinished.connect(on_load_finished)

    def on_tab_close_req(self, index):
        if self.has_placeholder and self.title_bar.tab_count == 1: return

        widget = self.title_bar.get_stacked_widget().widget(index)
        
        if self.has_placeholder and widget == self.placeholder:
             self.title_bar.remove_tab(index)
             self.has_placeholder = False
             return

        target_id = None
        for tid, data in self.tabs.items():
            if data['view'] == widget:
                target_id = tid
                break
        
        if target_id is not None:
            self.send_packet(CMD_CLOSE_TAB, target_id, b"")
            del self.tabs[target_id]
            self.title_bar.remove_tab(index)
            self.save_state()

    def read_socket(self):
        self.buffer += self.socket.readAll().data()
        while True:
            if len(self.buffer) < 9: break
            cmd, tab_id, length = struct.unpack('!BII', self.buffer[:9])
            if len(self.buffer) < 9 + length: break
            
            payload = self.buffer[9 : 9 + length]
            self.buffer = self.buffer[9 + length:]
            
            if cmd == CMD_SYNC_ACK:
                print("Sync OK. Restoring tabs...")
                if os.path.exists(STATE_FILE):
                    try:
                        with open(STATE_FILE, 'r') as f:
                            saved_ids = json.load(f)
                            for tid in saved_ids: 
                                self.create_tab_ui(int(tid))
                    except: pass
            
            elif cmd == CMD_SYNC_FAIL:
                print("Sync Failed/Rejected by server.")
                if os.path.exists(STATE_FILE): os.remove(STATE_FILE)
                self.request_new_tab()
            
            elif cmd == CMD_DATA:
                text = payload.decode('utf-8', errors='replace')
                
                # Auto-create tab if it doesn't exist (handle SYNC race conditions)
                if tab_id not in self.tabs:
                    self.create_tab_ui(tab_id)
                    self.save_state()
                
                # Check if loaded, if not buffer it
                if self.tabs[tab_id]['loaded']:
                    self.tabs[tab_id]['bridge'].dataSignal.emit(text)
                else:
                    self.tabs[tab_id]['buffer'].append(text)

    def save_state(self):
        ids = list(self.tabs.keys())
        # Atomic write to prevent file corruption on crash
        try:
            with tempfile.NamedTemporaryFile('w', delete=False, dir=os.getcwd()) as tf:
                json.dump(ids, tf)
                temp_name = tf.name
            
            if os.path.exists(STATE_FILE):
                os.remove(STATE_FILE)
            os.rename(temp_name, STATE_FILE)
        except Exception as e:
            print(f"Failed to save state: {e}")

    def on_disconnected(self):
        print("Disconnected.")
        if self.title_bar.tab_count == 0:
            self.close()

    def closeEvent(self, event):
        self.save_state()
        super().closeEvent(event)

if __name__ == "__main__":
    try:
        app = QApplication(sys.argv)
        window = ModernClient()
        window.show()
        sys.exit(app.exec())
    except SystemExit:
        pass 
    except Exception:
        traceback.print_exc()