#!/usr/bin/env bash
# Sourced by build_macos.sh / build_pkg_macos.sh.
#
# Why not ad-hoc ("-"): an ad-hoc signature's designated requirement is the exact
# cdhash, so EVERY rebuild looks like a new app to macOS privacy (TCC). Accessibility
# + Input Monitoring grants silently stop matching → the Enter/Send event tap fails
# ("event tap create failed") and desktop AI apps lose Monitor=App enforcement.
# A certificate-based signature keeps the requirement stable across rebuilds:
#   identifier "com.yespanchi.raksha" and certificate root = H"<cert>"
#
# Order: $RAKSHA_CODESIGN_ID → "Developer ID Application" (production / notarize)
#        → "YP Raksha Dev Signing" (local self-signed dev cert)
#        → "Apple Development/Distribution" (Xcode cert) → ad-hoc "-".

raksha_codesign_identity() {
  if [[ -n "${RAKSHA_CODESIGN_ID:-}" ]]; then
    echo "$RAKSHA_CODESIGN_ID"
    return
  fi
  local all
  all="$(security find-identity -p codesigning 2>/dev/null || true)"
  local devid
  devid="$(printf '%s\n' "$all" | grep -F 'Developer ID Application' | grep -v 'REVOKED\|EXPIRED' | head -n1 | awk '{print $2}')"
  if [[ -n "$devid" ]]; then
    echo "$devid"
    return
  fi
  # Self-signed dev cert is "not trusted" (CSSMERR_TP_NOT_TRUSTED) — still signs fine.
  local dev
  dev="$(printf '%s\n' "$all" | grep -F '"YP Raksha Dev Signing"' | head -n1 | awk '{print $2}')"
  if [[ -n "$dev" ]]; then
    echo "$dev"
    return
  fi
  # Apple Development / Distribution (Xcode account cert): requirement is
  # identifier + Apple anchor + team leaf — stable across rebuilds, so TCC grants stick.
  # Without this a dev Mac with only an Xcode cert silently fell back to ad-hoc and
  # every rebuild dropped Accessibility + Input Monitoring (ChatGPT desktop unguarded).
  local appledev
  appledev="$(printf '%s\n' "$all" | grep -E '"Apple (Development|Distribution):' | grep -v 'REVOKED\|EXPIRED' | head -n1 | awk '{print $2}')"
  if [[ -n "$appledev" ]]; then
    echo "$appledev"
    return
  fi
  echo "-"
}

# raksha_sign_app <path.app>  — sign + verify; falls back to ad-hoc if the identity fails.
raksha_sign_app() {
  local app="$1" id
  id="$(raksha_codesign_identity)"
  # Interrupted codesign leaves *.cstemp* siblings that break later --deep seals
  # ("cannot find code object on disk"). Strip those with Finder junk before signing.
  find "$app" \( -name '._*' -o -name '.DS_Store' -o -name '*.cstemp' -o -name '*.cstemp.*' \) -delete 2>/dev/null || true
  local extra=()
  if printf '%s' "$(security find-identity -p codesigning 2>/dev/null | grep -F "$id")" | grep -q 'Developer ID Application'; then
    # Notarization needs hardened runtime + secure timestamp (+ PyInstaller entitlements).
    extra=(--options runtime --timestamp --entitlements "$(dirname "${BASH_SOURCE[0]}")/raksha_entitlements.plist")
  fi
  local ok=0 try
  if [[ "$id" != "-" ]]; then
    for try in 1 2 3 4 5 6 7 8 9 10; do  # --timestamp needs Apple's server: retry network blips
      if codesign --force --deep --sign "$id" ${extra[@]+"${extra[@]}"} "$app" >/dev/null 2>&1; then
        ok=1; break
      fi
      echo "NOTE: codesign attempt $try failed — retrying in 20 s"; sleep 20
    done
  fi
  if [[ "$ok" == 1 ]]; then
    echo "Signed $(basename "$app") with stable identity $id"
  elif [[ ${#extra[@]} -gt 0 ]]; then
    # Timestamp server often flakes; keep Developer ID + hardened runtime with an explicit
    # --timestamp=none. Omitting the flag is NOT enough after a partial --timestamp pass:
    # nested Mach-Os can retain "timestamp expected" and deep-sign then fails.
    echo "WARNING: Developer ID+timestamp failed 10x — retrying with --timestamp=none"
    local ent
    ent="$(dirname "${BASH_SOURCE[0]}")/raksha_entitlements.plist"
    # Fresh copy drops leftover sealed xattrs / half-written CodeDirectories.
    local fresh
    fresh="$(mktemp -d)/$(basename "$app")"
    ditto --norsrc --noextattr "$app" "$fresh"
    find "$fresh" \( -name '._*' -o -name '.DS_Store' -o -name '*.cstemp' -o -name '*.cstemp.*' \) -delete 2>/dev/null || true
    if codesign --force --deep --sign "$id" --options runtime --timestamp=none \
      --entitlements "$ent" "$fresh" >/dev/null 2>&1; then
      rm -rf "$app"
      ditto --norsrc --noextattr "$fresh" "$app"
      rm -rf "$(dirname "$fresh")"
      echo "Signed $(basename "$app") with $id (timestamp=none — notarize later)"
      ok=1
    elif [[ "${RAKSHA_ALLOW_ADHOC_SIGN:-}" == "1" ]]; then
      rm -rf "$(dirname "$fresh")"
      echo "WARNING: Developer ID failed — RAKSHA_ALLOW_ADHOC_SIGN=1 → ad-hoc"
      codesign --force --deep --sign - "$app" >/dev/null
      echo "Signed $(basename "$app") ad-hoc"
      ok=1
    else
      rm -rf "$(dirname "$fresh")"
      echo "ERROR: Developer ID signing of $(basename "$app") failed — not falling back to ad-hoc."
      echo "  Fix Apple timestamp / network, or set RAKSHA_ALLOW_ADHOC_SIGN=1 for a local-only package."
      codesign --force --deep --sign "$id" ${extra[@]+"${extra[@]}"} "$app"  # show the real error
      return 1
    fi
  else
    [[ "$id" != "-" ]] && echo "WARNING: signing with $id failed — falling back to ad-hoc (TCC grants will NOT survive rebuilds)"
    codesign --force --deep --sign - "$app" >/dev/null
    echo "Signed $(basename "$app") ad-hoc"
  fi
  codesign --verify --deep --strict "$app"
}

# raksha_notarize <file.pkg|.zip|.dmg> — submit to Apple notary + staple.
# Needs a "Developer ID" signature and a keychain profile made once with:
#   xcrun notarytool store-credentials raksha-notary --apple-id <id> --team-id <team> --password <app-specific>
# Skipped (with a warning) when RAKSHA_NOTARY_PROFILE is unset — other Macs then show Gatekeeper warnings.
raksha_notarize() {
  local f="$1" prof="${RAKSHA_NOTARY_PROFILE:-}"
  if [[ -z "$prof" ]]; then
    echo "WARNING: RAKSHA_NOTARY_PROFILE not set — $(basename "$f") NOT notarized (Gatekeeper will warn on other Macs)."
    return 0
  fi
  echo "Notarizing $(basename "$f") (profile $prof)…"
  xcrun notarytool submit "$f" --keychain-profile "$prof" --wait
  xcrun stapler staple "$f" || echo "NOTE: staple skipped for $(basename "$f")"
}

# raksha_notarize_app <path.app> — zip → notary → staple the .app itself.
raksha_notarize_app() {
  local app="$1" prof="${RAKSHA_NOTARY_PROFILE:-}"
  if [[ -z "$prof" ]]; then
    echo "WARNING: RAKSHA_NOTARY_PROFILE not set — $(basename "$app") NOT notarized."
    return 0
  fi
  local z
  z="$(mktemp -d)/$(basename "$app" .app).zip"
  ditto -c -k --keepParent "$app" "$z"
  echo "Notarizing $(basename "$app") (profile $prof)…"
  xcrun notarytool submit "$z" --keychain-profile "$prof" --wait --output-format json > "$z.json" 2>&1 || true
  # Network timeout while polling: the submission is still on Apple's side — wait on its id.
  if ! grep -q '"status" *: *"\(Accepted\|Invalid\|Rejected\)"' "$z.json"; then
    local sid; sid="$(grep -oE '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}' "$z.json" | head -n1)"
    local w
    for w in 1 2 3 4 5; do
      [[ -z "$sid" ]] && break
      if xcrun notarytool wait "$sid" --keychain-profile "$prof" --output-format json > "$z.json" 2>&1 \
        && grep -q '"status"' "$z.json"; then break; fi
      echo "NOTE: notary wait attempt $w failed — retrying"; sleep 10
    done
  fi
  if grep -q '"status"' "$z.json"; then
    cat "$z.json"
    if grep -q '"status" *: *"Accepted"' "$z.json"; then
      xcrun stapler staple "$app"
    else
      local id; id="$(sed -nE 's/.*"id" *: *"([^"]+)".*/\1/p' "$z.json" | head -n1)"
      echo "ERROR: notarization not accepted — log:"
      [[ -n "$id" ]] && xcrun notarytool log "$id" --keychain-profile "$prof" || true
      return 1
    fi
  else
    cat "$z.json" 2>/dev/null || true
    return 1
  fi
}
