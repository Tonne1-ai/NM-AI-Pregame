(function () {
  const WS_BASE = "ws://localhost:8001";
  const API_BASE = "http://localhost:8001";
  let ws = null;
  let state = null;
  let playInterval = null;
  let trainPollInterval = null;
  let autoPlayOnConnect = false;
  let replay = [];
  let editMode = false;
  let selectedBot = 0;
  let useProxy = false;
  let replayPlayInterval = null;
  let replayFrames = null;
  let replayIndex = 0;
  let autoNightMode = false;

  function wsUrl() {
    const overrideInput = document.getElementById("wsUrlOverride");
    const override = overrideInput ? overrideInput.value.trim() : "";
    if (override) {
      return override;
    }
    const d = document.getElementById("difficulty").value;
    const mode = document.getElementById("runMode").value;
    return WS_BASE + "/ws?difficulty=" + encodeURIComponent(d) + "&mode=" + encodeURIComponent(mode);
  }

  function renderGrid() {
    if (!state || !state.grid) return;
    const g = document.getElementById("grid");
    g.innerHTML = "";
    const w = state.grid.width;
    const h = state.grid.height;
    const wallSet = new Set((state.grid.walls || []).map(([x, y]) => `${x},${y}`));
    const dropSet = new Set((state.drop_off_zones || []).map(([x, y]) => `${x},${y}`));
    const botPos = new Map((state.bots || []).map((b) => [`${b.position[0]},${b.position[1]}`, b]));
    const itemPos = new Map((state.items || []).map((i) => [`${i.position[0]},${i.position[1]}`, i]));

    g.style.gridTemplateColumns = `repeat(${w}, 24px)`;
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        const key = `${x},${y}`;
        const cell = document.createElement("div");
        cell.className = "cell";
        if (wallSet.has(key)) cell.classList.add("wall");
        else if (dropSet.has(key)) cell.classList.add("drop");
        if (botPos.has(key)) {
          cell.classList.add("bot");
          cell.textContent = "B" + botPos.get(key).id;
        } else if (itemPos.has(key)) {
          cell.classList.add("item");
          cell.textContent = (itemPos.get(key).type || "").slice(0, 1);
        }
        g.appendChild(cell);
      }
    }
  }

  function updateUI() {
    if (!state) return;
    document.getElementById("round").textContent = state.round ?? 0;
    document.getElementById("maxRounds").textContent = state.max_rounds ?? 300;
    document.getElementById("score").textContent = state.score ?? 0;
    document.getElementById("mapUpdated").textContent = state.map_updated_at || "–";
    document.getElementById("bestScore").textContent = state.best_score !== undefined ? state.best_score : "–";
    document.getElementById("bots").textContent = JSON.stringify(
      (state.bots || []).map((b) => ({ id: b.id, pos: b.position, inv: b.inventory })),
      null,
      2
    );
    document.getElementById("orders").textContent = JSON.stringify(
      (state.orders || []).map((o) => ({ status: o.status, required: o.items_required, delivered: o.items_delivered })),
      null,
      2
    );
    renderGrid();
  }

  function isRealApiUrl(url) {
    const u = (url || "").trim();
    return u.startsWith("wss://") || u.indexOf("game.ainm.no") !== -1;
  }

  function connect() {
    if (ws && ws.readyState === WebSocket.OPEN) ws.close();
    replay = [];
    const url = wsUrl();
    useProxy = isRealApiUrl(url);
    document.getElementById("wsStatus").textContent = "Kobler til...";
    const connectUrl = useProxy ? WS_BASE + "/ws-proxy" : url;
    ws = new WebSocket(connectUrl);
    ws.onopen = () => {
      if (useProxy) {
        document.getElementById("wsStatus").textContent = "Sender til ekte API via Replika-proxy...";
        ws.send(JSON.stringify({ target_url: url }));
        document.getElementById("neste").disabled = true;
        document.getElementById("playPause").disabled = true;
      } else {
        document.getElementById("wsStatus").textContent = "Koblet til " + url;
        document.getElementById("neste").disabled = false;
        document.getElementById("playPause").disabled = false;
        if (autoPlayOnConnect) {
          autoPlayOnConnect = false;
          togglePlay();
        }
      }
    };
    ws.onmessage = (ev) => {
      const data = JSON.parse(ev.data);
      if (data.error) {
        document.getElementById("wsStatus").textContent = "Feil: " + data.error;
        return;
      }
      if (data.type === "saved_run") {
        document.getElementById("lagreStatus").textContent = "Lagret! Beste score: " + (data.best_score ?? "–");
        if (data.best_score !== undefined) document.getElementById("bestScore").textContent = data.best_score;
        return;
      }
      if (data.type === "game_over") {
        document.getElementById("wsStatus").textContent =
          "Game over. Poeng: " + (data.score ?? "?") +
          (data.best_updated ? " (ny beste score!)" : "") +
          (data.error ? " " + data.error : "");
        if (data.best_score !== undefined) document.getElementById("bestScore").textContent = data.best_score;
        stopPlay();
        return;
      }
      state = data;
      replay.push(state);
      if (useProxy) document.getElementById("wsStatus").textContent = "Ekte API – Replika-bot kjører";
      updateUI();
      updateBotChoices();
    };
    ws.onclose = () => {
      document.getElementById("wsStatus").textContent = "Frakoblet";
    };
    ws.onerror = () => {
      document.getElementById("wsStatus").textContent = "Feil (sjekk at API kjører på 8001)";
    };
  }

  function sendStep(override) {
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    var payload = { use_baseline: true };
    if (override) {
      payload.override = { bot: selectedBot, action: override };
      payload.manual_only = true;
    }
    ws.send(JSON.stringify(payload));
  }

  function stopPlay() {
    if (playInterval) clearInterval(playInterval);
    playInterval = null;
    document.getElementById("playPause").textContent = "Play";
  }

  function getTicksMs() {
    var v = parseFloat(document.getElementById("ticksPerSec").value) || 2;
    return Math.max(100, 1000 / v);
  }

  function togglePlay() {
    if (playInterval) {
      stopPlay();
      return;
    }
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    document.getElementById("playPause").textContent = "Stopp";
    var ms = getTicksMs();
    playInterval = setInterval(function () { sendStep(); }, ms);
  }

  function updateBotChoices() {
    var el = document.getElementById("botChoices");
    var label = document.getElementById("activeBotLabel");
    if (label) label.textContent = "B" + selectedBot;
    if (!state || !state.bots) return;
    el.innerHTML = "";
    (state.bots || []).forEach(function (b) {
      var btn = document.createElement("button");
      btn.textContent = "B" + b.id;
      btn.className = "botChoice" + (b.id === selectedBot ? " active" : "");
      btn.setAttribute("data-bot-id", String(b.id));
      el.appendChild(btn);
    });
  }

  var keyToAction = {
    ArrowUp: "move_up",
    ArrowDown: "move_down",
    ArrowLeft: "move_left",
    ArrowRight: "move_right",
    p: "pick_up",
    P: "pick_up",
    l: "drop_off",
    L: "drop_off",
  };

  function onKeyDown(e) {
    var action = keyToAction[e.key];
    if (!action) return;
    if (!editMode) return;
    e.preventDefault();
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      document.getElementById("editStatus").textContent = "Koble til først (Se beste eller Koble til WS).";
      return;
    }
    sendStep(action);
    document.getElementById("editStatus").textContent = "B" + selectedBot + " → " + action;
    setTimeout(function () {
      if (document.getElementById("editStatus").textContent.indexOf("→") !== -1) {
        document.getElementById("editStatus").textContent = "På – B" + selectedBot + " aktiv. Bruk piltaster, P/L.";
      }
    }, 400);
  }

  function updateTrainProgress(data) {
    document.getElementById("trainStep").textContent = data.step ?? "–";
    document.getElementById("trainTotal").textContent = data.total_steps ?? "–";
    document.getElementById("trainMaxScore").textContent = data.max_score != null ? data.max_score : "–";
    document.getElementById("trainLastScore").textContent = data.last_score != null ? data.last_score : "–";
    document.getElementById("trainLastSteps").textContent = data.last_steps != null ? data.last_steps : "–";
    document.getElementById("trainEpisodes").textContent = data.episode_count != null ? data.episode_count : "–";
    document.getElementById("trainError").textContent = data.error || "";
    document.getElementById("trainError").style.display = data.error ? "block" : "none";
    const doneEl = document.getElementById("trainDone");
    if (data.eval_score != null && !data.running) {
      doneEl.textContent = "Ferdig. Eval score: " + data.eval_score +
        (data.best_updated ? " (ny beste bot!)" : " (beste: " + (data.prev_best ?? "–") + ")");
      doneEl.style.display = "block";
    } else {
      doneEl.style.display = "none";
    }
    const hist = data.history || [];
    const histEl = document.getElementById("trainHistory");
    if (hist.length === 0) {
      histEl.innerHTML = "";
    } else {
      const recent = hist.slice(-15).reverse();
      histEl.innerHTML = "<strong>Siste episoder (score / steg):</strong><br>" +
        recent.map(function (e) {
          const maxStr = e.max_score != null ? " / " + e.max_score : "";
          return e.score + maxStr + " – " + (e.steps ?? "?") + " steg";
        }).join("<br>");
    }
  }

  function pollTrainStatus() {
    fetch(API_BASE + "/api/train/status")
      .then(function (r) { return r.json(); })
      .then(updateTrainProgress)
      .catch(function () {
        document.getElementById("trainError").textContent = "Kunne ikke hente status (er API på 8001?)";
        document.getElementById("trainError").style.display = "block";
      });
  }

  function startTrainPolling() {
    if (trainPollInterval) clearInterval(trainPollInterval);
    pollTrainStatus();
    trainPollInterval = setInterval(pollTrainStatus, 2000);
  }

  function stopTrainPolling() {
    if (trainPollInterval) {
      clearInterval(trainPollInterval);
      trainPollInterval = null;
    }
    pollTrainStatus();
  }

  document.getElementById("trainStart").addEventListener("click", function () {
    const difficulty = document.getElementById("trainDifficulty").value;
    const phase = document.getElementById("trainPhase").value;
    const timesteps = parseInt(document.getElementById("trainTimesteps").value, 10) || 100000;
    document.getElementById("trainStart").disabled = true;
    document.getElementById("trainStop").disabled = false;
    document.getElementById("trainDone").style.display = "none";
    document.getElementById("trainError").textContent = "";
    fetch(API_BASE + "/api/train/start?difficulty=" + encodeURIComponent(difficulty) +
      "&phase=" + encodeURIComponent(phase) + "&timesteps=" + timesteps, { method: "POST" })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (data.ok) {
          startTrainPolling();
        } else {
          document.getElementById("trainError").textContent = data.error || "Kunne ikke starte";
          document.getElementById("trainStart").disabled = false;
          document.getElementById("trainStop").disabled = true;
        }
      })
      .catch(function () {
        document.getElementById("trainError").textContent = "Feil ved start (sjekk at API kjører)";
        document.getElementById("trainStart").disabled = false;
        document.getElementById("trainStop").disabled = true;
      });
  });

  document.getElementById("trainStop").addEventListener("click", function () {
    fetch(API_BASE + "/api/train/stop", { method: "POST" })
      .then(function () { stopTrainPolling(); })
      .catch(function () {});
    document.getElementById("trainStop").disabled = true;
  });

  setInterval(function () {
    fetch(API_BASE + "/api/train/status")
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (data.running) {
          document.getElementById("trainStart").disabled = true;
          document.getElementById("trainStop").disabled = false;
          if (data.mode === "night_mock_continuous") {
            autoNightMode = true;
            document.getElementById("nightMock").textContent = "Stopp nattmodus";
          }
          if (!trainPollInterval) startTrainPolling();
          updateTrainProgress(data);
        } else {
          document.getElementById("trainStart").disabled = false;
          document.getElementById("trainStop").disabled = true;
          if (autoNightMode) {
            autoNightMode = false;
            document.getElementById("nightMock").textContent = "Nattmodus (mock)";
          }
          if (trainPollInterval) stopTrainPolling();
          updateTrainProgress(data);
        }
      })
      .catch(function () {});
  }, 4000);

  document.getElementById("connect").addEventListener("click", connect);
  document.getElementById("neste").addEventListener("click", function () { sendStep(); });
  document.getElementById("playPause").addEventListener("click", togglePlay);

  document.getElementById("seBeste").addEventListener("click", function () {
    var overrideInput = document.getElementById("wsUrlOverride");
    if (overrideInput) overrideInput.value = "";
    autoNightMode = false;
    autoPlayOnConnect = true;
    connect();
  });

  document.getElementById("nightMock").addEventListener("click", function () {
    if (autoNightMode) {
      fetch(API_BASE + "/api/train/night/stop", { method: "POST" }).finally(function () {
        autoNightMode = false;
        document.getElementById("nightMock").textContent = "Nattmodus (mock)";
        document.getElementById("wsStatus").textContent = "Natt-trening stoppet.";
      });
      return;
    }
    autoNightMode = true;
    document.getElementById("runMode").value = "mock";
    document.getElementById("nightMock").textContent = "Stopp nattmodus";
    document.getElementById("wsStatus").textContent = "Starter kontinuerlig natt-trening (mock)...";
    fetch(API_BASE + "/api/train/night/start?difficulty=" + encodeURIComponent(document.getElementById("difficulty").value), {
      method: "POST"
    })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (!data.ok) {
          autoNightMode = false;
          document.getElementById("nightMock").textContent = "Nattmodus (mock)";
          document.getElementById("wsStatus").textContent = data.error || "Kunne ikke starte nattmodus.";
          return;
        }
        startTrainPolling();
        document.getElementById("wsStatus").textContent = "Natt-trening kjører kontinuerlig. La denne stå oppe.";
      })
      .catch(function () {
        autoNightMode = false;
        document.getElementById("nightMock").textContent = "Nattmodus (mock)";
        document.getElementById("wsStatus").textContent = "Feil ved start av nattmodus.";
      });
  });

  function stopReplayPlayback() {
    if (replayPlayInterval) {
      clearInterval(replayPlayInterval);
      replayPlayInterval = null;
    }
  }

  document.getElementById("spillAvLagret").addEventListener("click", function () {
    if (replayPlayInterval) {
      stopReplayPlayback();
      document.getElementById("wsStatus").textContent = "Avspilling stoppet.";
      return;
    }
    var difficulty = document.getElementById("difficulty").value;
    document.getElementById("wsStatus").textContent = "Henter lagret kjøring...";
    fetch(API_BASE + "/api/replay/latest?difficulty=" + encodeURIComponent(difficulty))
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (!data.ok || !data.replay || data.replay.length === 0) {
          document.getElementById("wsStatus").textContent = data.error || "Ingen lagret kjøring. Spill og klikk «Lagre» først.";
          return;
        }
        replayFrames = data.replay;
        replayIndex = 0;
        state = replayFrames[0];
        updateUI();
        var score = data.score != null ? data.score : "?";
        document.getElementById("wsStatus").textContent = "Spiller av lagret kjøring (" + score + " poeng) – klikk igjen for å stoppe.";
        var ms = Math.max(20, 1000 / (parseFloat(document.getElementById("ticksPerSec").value) || 2));
        replayPlayInterval = setInterval(function () {
          replayIndex += 1;
          if (replayIndex >= replayFrames.length) {
            stopReplayPlayback();
            document.getElementById("wsStatus").textContent = "Avspilling ferdig (" + score + " poeng).";
            return;
          }
          state = replayFrames[replayIndex];
          updateUI();
        }, ms);
      })
      .catch(function () {
        document.getElementById("wsStatus").textContent = "Kunne ikke hente replay (er API på 8001?).";
      });
  });

  document.getElementById("toggleEdit").addEventListener("click", function () {
    editMode = !editMode;
    var panel = document.getElementById("editPanel");
    var status = document.getElementById("editStatus");
    panel.style.display = editMode ? "block" : "none";
    status.textContent = editMode ? "På – velg bot og bruk knapper" : "";
    updateBotChoices();
  });

  document.getElementById("botChoices").addEventListener("click", function (e) {
    var botId = e.target.getAttribute("data-bot-id");
    if (botId != null) {
      selectedBot = parseInt(botId, 10);
      editMode = true;
      document.getElementById("editPanel").style.display = "block";
      document.getElementById("editStatus").textContent = "På – B" + selectedBot + " aktiv. Bruk piltaster, P/L.";
      updateBotChoices();
    }
  });

  document.addEventListener("keydown", onKeyDown);

  document.querySelectorAll(".act").forEach(function (btn) {
    btn.addEventListener("click", function () {
      if (!editMode || !ws || ws.readyState !== WebSocket.OPEN) return;
      var action = btn.dataset.action;
      sendStep(action);
    });
  });

  document.getElementById("lagreRun").addEventListener("click", function () {
    if (!ws || ws.readyState !== WebSocket.OPEN || !state) {
      document.getElementById("lagreStatus").textContent = "Koble til og spill først.";
      return;
    }
    document.getElementById("lagreStatus").textContent = "Lagrer...";
    ws.send(JSON.stringify({ save_run_as_best: true, score: state.score, replay: replay }));
  });
})();
