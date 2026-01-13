# setup_assets.py
import os
import urllib.request

ASSETS = [
    ("https://cdn.jsdelivr.net/npm/xterm@5.3.0/lib/xterm.js", "libs/xterm.js"),
    ("https://cdn.jsdelivr.net/npm/xterm@5.3.0/css/xterm.css", "libs/xterm.css"),
    ("https://cdn.jsdelivr.net/npm/xterm-addon-fit@0.8.0/lib/xterm-addon-fit.js", "libs/xterm-addon-fit.js"),
    ("https://cdn.jsdelivr.net/npm/xterm-addon-web-links@0.9.0/lib/xterm-addon-web-links.js", "libs/xterm-addon-web-links.js"),
]

def download_assets():
    if not os.path.exists("libs"):
        os.makedirs("libs")
        print("Created 'libs' directory.")

    for url, path in ASSETS:
        print(f"Downloading {os.path.basename(path)}...")
        try:
            urllib.request.urlretrieve(url, path)
        except Exception as e:
            print(f"Failed to download {url}: {e}")

    print("\n[SUCCESS] Assets downloaded. You can now run client.py.")

if __name__ == "__main__":
    download_assets()