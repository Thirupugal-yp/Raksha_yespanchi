(function () {
  var badge = document.getElementById("status-badge");
  var badgeText = document.getElementById("badge-text");
  var heroCard = document.getElementById("hero-card");
  var heroTitle = document.getElementById("hero-title");
  var heroDesc = document.getElementById("hero-desc");

  function paint(kind, badgeLabel, title, desc) {
    if (badge) badge.className = "status-badge" + (kind ? " " + kind : "");
    if (badgeText) badgeText.textContent = badgeLabel;
    if (heroCard) heroCard.className = "hero-card" + (kind ? " " + kind : "");
    if (heroTitle) heroTitle.textContent = title;
    if (heroDesc) heroDesc.textContent = desc;
  }

  function setConnected() {
    paint("", "ACTIVE", "Protected & Active", "Connected to YP-Raksha Desktop Agent");
  }

  function setTampered() {
    paint("tampered", "TAMPER ALERT", "Tamper Detected", "Unauthorized modification attempted");
  }

  function setOff() {
    paint("off", "OFF", "Guard Agent Off", "YP Raksha is turned off — Turn On to protect");
  }

  function setRemoved() {
    paint("removed", "REMOVED", "Guard Removed", "Desktop agent uninstalled — install YP_Raksha to reconnect");
  }

  function setSearching() {
    paint("standby", "SEARCHING", "Connecting to Agent", "Looking for YP Raksha — will connect automatically");
  }

  function paintFromStoredStatus(status) {
    if (status === "connected") setConnected();
    else if (status === "off") setOff();
    else if (status === "removed") setRemoved();
    else setSearching();
  }

  function refresh() {
    if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
      chrome.storage.local.get(["agent_link_status", "cached_tampered"], function (res) {
        if (res && res.cached_tampered) {
          setTampered();
        } else {
          paintFromStoredStatus((res && res.agent_link_status) || "searching");
        }
      });
    } else {
      setSearching();
    }

    if (typeof resolveGuardBase !== "function") {
      return;
    }
    resolveGuardBase(function (base) {
      if (!base) {
        if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
          chrome.storage.local.get(["agent_link_status", "cached_tampered"], function (res) {
            if (res && res.cached_tampered) setTampered();
            else paintFromStoredStatus((res && res.agent_link_status) || "searching");
          });
        } else {
          setSearching();
        }
        return;
      }
      fetch(base + "/extension/rules", {
        method: "GET",
        cache: "no-store",
        headers: { "X-Browser-Guard-Extension": "1" }
      })
        .then(function (r) {
          if (!r.ok) throw new Error("status");
          return r.json();
        })
        .then(function (data) {
          if (data && data.uninstalling) {
            setRemoved();
            if (chrome && chrome.storage && chrome.storage.local) {
              chrome.storage.local.set({ agent_link_status: "removed", agent_link_at: Date.now() });
            }
            return;
          }
          if (data && data.agent_off) {
            setOff();
            if (chrome && chrome.storage && chrome.storage.local) {
              chrome.storage.local.set({ agent_link_status: "off", agent_link_at: Date.now() });
            }
            return;
          }
          if (data && Array.isArray(data.rules)) {
            if (data.tampered) {
              setTampered();
            } else {
              setConnected();
            }
            if (chrome && chrome.storage && chrome.storage.local) {
              chrome.storage.local.set({
                cached_rules: data.rules,
                cached_tampered: !!data.tampered,
                agent_link_status: data.tampered ? "connected" : "connected",
                agent_link_at: Date.now()
              });
            }
          } else {
            setSearching();
          }
        })
        .catch(function () {
          // Probe/rules failed — keep SEARCHING (do not flash false Off while hunting EXE).
          if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
            chrome.storage.local.get(["agent_link_status"], function (res) {
              var st = (res && res.agent_link_status) || "searching";
              if (st === "removed") setRemoved();
              else if (st === "off") setOff();
              else if (st === "connected") setSearching(); // EXE briefly unreachable → search again
              else setSearching();
            });
          } else {
            setSearching();
          }
        });
    });
  }

  refresh();
  setInterval(refresh, 1500);
})();
