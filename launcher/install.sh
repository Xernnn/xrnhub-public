#!/bin/sh
# Installs or updates "search everything" on this laptop, for this user, or does nothing twice:
#
#     launcher/install.sh [https://<server>/xrnhub]
#
#   ~/.local/lib/xrn-search            the helper, with its copy of the hub's find.py
#   ~/.local/bin/xrn-search            the command, which the xrnhub window looks for too
#   ~/.config/xrn-search/config.json   the hub's address, when one is given
#   ~/.config/omarchy/plugins          the search panel, <user>.xrnsearch (where Omarchy is)
#
# It touches neither the keyring, nor the menu, nor the keys: what's left to do is printed at the end.
set -eu

die() { echo "install.sh: $1" >&2; exit 1; }

here=$(cd -- "$(dirname -- "$0")" && pwd)
config=${XDG_CONFIG_HOME:-$HOME/.config}
lib=$HOME/.local/lib/xrn-search
bin=$HOME/.local/bin
server=${1-}

case $server in
'' | https://?*) ;;
*) die "the hub's address starts with https://" ;;
esac
case $server in
*[!A-Za-z0-9:/._~-]*) die "that isn't a plain address" ;;
esac
# The system's own, by its full name: what starts the helper may have another one first on its PATH, or none.
python=/usr/bin/python3
"$python" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null || die "$python has to be Python 3.11 or later"
user=$(id -un | tr 'A-Z' 'a-z' | tr -cd 'a-z0-9_-')
[ -n "$user" ] || die "no user name"

# [folder] takes the place of what was there, whole: a copy cut short never leaves half of one.
swap_in() {
  rm -rf "$1.old"
  [ ! -d "$1" ] || mv "$1" "$1.old"
  mv "$1.new" "$1"
  rm -rf "$1.old"
}

mkdir -p "$lib" "$bin"
rm -rf "$lib.new"
mkdir "$lib.new"
cp "$here/xrn-search" "$here/find.py" "$lib.new/"
chmod 755 "$lib.new/xrn-search"
swap_in "$lib"
cat > "$bin/.xrn-search.new" <<END
#!/bin/sh
exec $python -I "\$HOME/.local/lib/xrn-search/xrn-search" "\$@"
END
chmod 755 "$bin/.xrn-search.new"
mv "$bin/.xrn-search.new" "$bin/xrn-search"

if [ -n "$server" ]; then
  mkdir -p "$config/xrn-search"
  printf '{"server": "%s"}\n' "$server" > "$config/xrn-search/.config.new"
  mv "$config/xrn-search/.config.new" "$config/xrn-search/config.json"
fi

plugin=
if [ -d "$config/omarchy" ]; then
  plugin=$user.xrnsearch
  # Made beside the plugins and not among them: the shell looks at every folder in there.
  folder=$config/omarchy/plugins/$plugin
  new=$config/omarchy/.$plugin.new
  rm -rf "$new"
  mkdir -p "$new/i18n" "$new/apps" "$config/omarchy/plugins"
  for file in "$here"/omarchy-plugin/*.* "$here"/omarchy-plugin/i18n/*; do
    sed "s/@USER@/$user/g" "$file" > "$new/${file#"$here/omarchy-plugin/"}"
  done
  for app in xrncal xrnwal xrnhome xrnloop xrnmark xrnimg xrnins xrnmail xrnnote; do
    cp "$here/../web/apps/$app.svg" "$new/apps/"
  done
  rm -rf "$folder"
  mv "$new" "$folder"
fi

echo "Installed. Next, the first time:"
[ -e "$config/xrn-search/config.json" ] || echo "  launcher/install.sh https://<server>/xrnhub     the hub's address"
echo "  xrn-secret set hub-search                       the hub's read-only token, then: xrn-secret runtime"
if [ -n "$plugin" ]; then
  echo "  omarchy plugin enable $plugin"
  echo "  in ~/.config/omarchy/extensions/omarchy-menu.jsonc, the menu's Search row:"
  printf '    "search": {"icon":"󰍉","label":"Search","aliases":["find"],"action":"omarchy-shell shell toggle %s"},\n' "$plugin"
  echo "  in ~/.config/hypr/bindings.lua, its key:"
  printf '    o.bind("SUPER + E", "Search", { panel = "%s" })\n' "$plugin"
  echo "After an update: omarchy restart shell"
fi
