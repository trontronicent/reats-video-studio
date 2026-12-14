# Sourced by install.sh and start_video_studio.sh: env_value FILE KEY prints one value of a .env file.
# Same rules as installer/envfile.py (and read_env.ps1 on Windows): UTF-8 or UTF-16 with BOM, "export ",
# spaces around "=", quotes, " # comment", the last entry wins. Nothing is ever executed from the file.
env_value() {
    local file="$1" key="$2" text line v out=""
    [ -f "$file" ] || return 0
    case "$(od -An -tx1 -N2 "$file" | tr -d ' \n')" in
        fffe|feff) text="$(iconv -f UTF-16 -t UTF-8 "$file" 2>/dev/null)" ;;
        *) text="$(cat "$file")" ;;
    esac
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"
        line="${line#$'\xef\xbb\xbf'}"
        line="$(printf '%s' "$line" | sed -E 's/^[[:space:]]*(export[[:space:]]+)?//')"
        case "$line" in "$key"*) ;; *) continue ;; esac
        v="${line#"$key"}"
        v="$(printf '%s' "$v" | sed -E 's/^[[:space:]]*//')"
        case "$v" in =*) ;; *) continue ;; esac
        v="$(printf '%s' "${v#=}" | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//')"
        if [ "${#v}" -ge 2 ] && { [ "${v:0:1}" = '"' ] || [ "${v:0:1}" = "'" ]; } && [ "${v: -1}" = "${v:0:1}" ]; then
            v="${v:1:${#v}-2}"
        else
            v="$(printf '%s' "$v" | sed -E 's/[[:space:]]+#.*$//; s/[[:space:]]+$//')"
        fi
        out="$v"
    done <<< "$text"
    printf '%s' "$out"
}

