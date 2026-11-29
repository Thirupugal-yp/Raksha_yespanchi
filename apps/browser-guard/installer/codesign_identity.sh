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
  find "$app" \( -name '._*' -o -name '.DS_Store' \) -delete 2>/dev/null || true
  if [[ "$id" != "-" ]] && codesign --force --deep --sign "$id" "$app" >/dev/null 2>&1; then
    echo "Signed $(basename "$app") with stable identity $id"
  else
    [[ "$id" != "-" ]] && echo "WARNING: signing with $id failed — falling back to ad-hoc (TCC grants will NOT survive rebuilds)"
    codesign --force --deep --sign - "$app" >/dev/null
    echo "Signed $(basename "$app") ad-hoc"
  fi
  codesign --verify --deep --strict "$app"
}
