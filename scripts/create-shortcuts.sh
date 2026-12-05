#!/bin/bash
# Creates macOS .webloc shortcuts on the Desktop that open the local desk and notifications pages.
root="${VINYLOPS_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
dest="${1:-$HOME/Desktop}"
make_webloc() {
  cat > "$dest/$1.webloc" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>URL</key>
  <string>file://$root/data/$2</string>
</dict>
</plist>
EOF
}
make_webloc "VinylOps Desk" desk.html
make_webloc "VinylOps Notifications" notifications.html
echo "Shortcuts written to $dest"
