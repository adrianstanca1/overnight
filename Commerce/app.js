(function () {
  "use strict";

  var views = Array.prototype.slice.call(document.querySelectorAll(".screen[data-view]"));
  var drawer = document.getElementById("drawer");
  var scrim = document.getElementById("scrim");
  var toastEl = document.getElementById("toast");
  var modal = document.getElementById("pricingModal");
  var historyList = document.getElementById("historyList");
  var toastTimer = null;
  var currentMode = "video";
  var currentTool = null;
  var activeToolKey = null;
  var activeStyle = "";
  var selectedPlan = "pro";

  function apiFetch(path, options) {
    var controller = new AbortController();
    var timer = window.setTimeout(function () { controller.abort(); }, 4500);
    return fetch(path, Object.assign({credentials: "same-origin", signal: controller.signal}, options || {}))
      .then(function (response) {
        return response.text().then(function (text) {
          var data = null;
          try { data = text ? JSON.parse(text) : null; } catch (error) { data = null; }
          if (!response.ok) {
            var message = (data && (data.message || data.error || data.detail)) || ("HTTP " + response.status);
            var err = new Error(message);
            err.status = response.status;
            err.data = data;
            throw err;
          }
          return data;
        });
      })
      .finally(function () { window.clearTimeout(timer); });
  }

  function apiFetchLong(path, options, timeout) {
    var controller = new AbortController();
    var timer = window.setTimeout(function () { controller.abort(); }, timeout || 120000);
    return fetch(path, Object.assign({credentials: "same-origin", signal: controller.signal}, options || {}))
      .then(function (response) {
        return response.text().then(function (text) {
          var data = null;
          try { data = text ? JSON.parse(text) : null; } catch (error) { data = null; }
          if (!response.ok) {
            var message = data && (data.error || data.detail) ? data.error : "HTTP " + response.status;
            var error = new Error(message);
            error.status = response.status;
            error.data = data;
            throw error;
          }
          return data;
        });
      })
      .finally(function () { window.clearTimeout(timer); });
  }

  function showToast(message) {
    if (!toastEl) return;
    toastEl.textContent = message;
    toastEl.classList.add("show");
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () {
      toastEl.classList.remove("show");
    }, 3200);
  }

  function isView(name) {
    return views.some(function (view) {
      return view.dataset.view === name;
    });
  }

  function showView(name, updateHash) {
    if (!isView(name)) name = "home";
    views.forEach(function (view) {
      var active = view.dataset.view === name;
      view.classList.toggle("active", active);
      view.hidden = !active;
    });
    if (updateHash !== false) {
      window.history.replaceState(null, "", "#" + name);
    }
    var app = document.getElementById("app");
    if (app) app.classList.toggle("with-subbar", name !== "home");
    closeDrawer(false);
    window.scrollTo({ top: 0, behavior: "auto" });
  }

  function openDrawer() {
    if (!drawer) return;
    drawer.hidden = false;
    window.requestAnimationFrame(function () {
      drawer.classList.add("open");
    });
    document.querySelectorAll("#menuBtn, #menuBtn2").forEach(function (button) {
      button.setAttribute("aria-expanded", "true");
    });
    if (scrim) scrim.hidden = false;
  }

  function closeDrawer(animate) {
    if (!drawer) return;
    drawer.classList.remove("open");
    document.querySelectorAll("#menuBtn, #menuBtn2").forEach(function (button) {
      button.setAttribute("aria-expanded", "false");
    });
    if (scrim) scrim.hidden = true;
    if (animate === false) {
      drawer.hidden = true;
      return;
    }
    window.setTimeout(function () {
      if (!drawer.classList.contains("open")) drawer.hidden = true;
    }, 230);
  }

  function openModal() {
    if (!modal) return;
    modal.hidden = false;
    var close = document.getElementById("closePricing");
    if (close) close.focus();
  }

  function closeModal() {
    if (!modal) return;
    modal.hidden = true;
  }

  // Deep links: follow the hash, including changes made by the browser back/forward buttons.
  var initialView = (window.location.hash || "#home").slice(1);
  if (isView(initialView)) showView(initialView, false);
  window.addEventListener("hashchange", function () {
    var name = (window.location.hash || "#home").slice(1);
    if (isView(name)) showView(name, false);
  });

  // Clock
  function updateClock() {
    var clock = document.getElementById("clock");
    if (!clock) return;
    clock.textContent = new Date().toLocaleTimeString("ro-RO", { hour: "2-digit", minute: "2-digit" });
  }
  updateClock();
  window.setInterval(updateClock, 30000);

  // Navigation links
  document.addEventListener("click", function (event) {
    var link = event.target.closest('a[href^="#"]');
    if (!link) return;
    var target = link.getAttribute("href").slice(1);
    if (isView(target)) {
      event.preventDefault();
      showView(target);
    }
  });

  // Quick tiles and data-go buttons
  document.addEventListener("click", function (event) {
    var go = event.target.closest("[data-go]");
    if (go) {
      event.preventDefault();
      showView(go.dataset.go);
    }
  });

  // Back buttons
  document.addEventListener("click", function (event) {
    var back = event.target.closest("[data-back]");
    if (back) {
      event.preventDefault();
      showView("home");
    }
  });

  // Drawer buttons
  var menuButtons = document.querySelectorAll("#menuBtn, #menuBtn2");
  menuButtons.forEach(function (button) {
    button.addEventListener("click", openDrawer);
  });

  var closeDrawerButton = document.getElementById("closeDrawer");
  if (closeDrawerButton) closeDrawerButton.addEventListener("click", function () { closeDrawer(true); });

  var drawerBrand = document.getElementById("drawerBrand");
  if (drawerBrand) drawerBrand.addEventListener("click", function () { showView("home"); });

  var createBig = document.getElementById("createBig");
  if (createBig) createBig.addEventListener("click", function () { showView("create"); });

  if (scrim) scrim.addEventListener("click", function () { closeDrawer(true); });

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      if (modal && !modal.hidden) closeModal();
      else if (drawer && !drawer.hidden) closeDrawer(true);
    }
  });

  // Toast buttons
  document.addEventListener("click", function (event) {
    var toastTrigger = event.target.closest("[data-toast]");
    if (!toastTrigger) return;
    if (toastTrigger.tagName === "BUTTON" || toastTrigger.tagName === "A") {
      event.preventDefault();
    }
    showToast(toastTrigger.dataset.toast || "Demo: această acțiune nu este activă.");
  });

  // Filters
  var filters = Array.prototype.slice.call(document.querySelectorAll(".filter"));
  function applyHomeFilter(label) {
    var key = (label || "All").toLowerCase();
    var tiles = Array.prototype.slice.call(document.querySelectorAll(".quick-tile"));
    tiles.forEach(function (tile) {
      var t = (tile.textContent || "").toLowerCase();
      var show = key === "all";
      if (key.indexOf("images") !== -1) show = /images|clips|video|upscaler/.test(t);
      else if (key.indexOf("editing") !== -1) show = /upscaler|tools|clips|video/.test(t);
      else if (key.indexOf("websites") !== -1) show = false;
      else if (key.indexOf("styles") !== -1) show = /styles/.test(t);
      tile.classList.toggle("is-muted", !show);
      tile.style.opacity = show ? "" : "0.35";
    });
    var note = document.getElementById("filterNote");
    if (!note) {
      note = document.createElement("p");
      note.id = "filterNote";
      note.className = "fine";
      var filtersEl = document.querySelector(".filters");
      if (filtersEl && filtersEl.parentNode) filtersEl.parentNode.insertBefore(note, filtersEl.nextSibling);
    }
    if (note) {
      if (key.indexOf("websites") !== -1) {
        note.textContent = "Website-urile nu sunt o unealtă de generare aici. Folosește Chat/Agent pentru text, sau deschide Tools/Styles.";
      } else if (key === "all") {
        note.textContent = "";
      } else {
        note.textContent = "Filtru activ: " + label + ".";
      }
    }
  }
  filters.forEach(function (filter) {
    filter.addEventListener("click", function () {
      filters.forEach(function (item) {
        item.classList.remove("active");
        item.setAttribute("aria-selected", "false");
      });
      filter.classList.add("active");
      filter.setAttribute("aria-selected", "true");
      applyHomeFilter((filter.textContent || "All").trim());
    });
  });

  // Prompt form: send the idea to Create and generate it.
  var promptForm = document.getElementById("promptForm");
  if (promptForm) {
    promptForm.addEventListener("submit", function (event) {
      event.preventDefault();
      var input = document.getElementById("promptInput");
      var value = input ? input.value.trim() : "";
      if (!value) {
        showToast("Write an idea first.");
        return;
      }
      var createPrompt = document.getElementById("createPrompt");
      if (createPrompt) createPrompt.value = value;
      showView("create");
      var send = document.getElementById("createPromptSend");
      if (send) send.click();
      else generate();
    });
  }

  // Generate a real file through the backend.
  var generateBtn = document.getElementById("generateBtn");
  var generateNote = document.getElementById("generateNote");

  function clearUpload() {
    var input = document.getElementById("uploadInput");
    if (input) input.value = "";
    var text = document.getElementById("uploadText");
    var sub = document.getElementById("uploadSub");
    var clear = document.getElementById("clearUpload");
    if (text) text.textContent = "UPLOAD IMAGE OR VIDEO";
    if (sub) sub.textContent = "Click to choose a file, or paste an image.";
    if (clear) clear.hidden = true;
  }

  function clearResult() {
    var card = document.getElementById("resultCard");
    if (card) card.hidden = true;
    var image = document.getElementById("resultImage");
    var video = document.getElementById("resultVideo");
    var link = document.getElementById("resultLink");
    if (image) { image.hidden = true; image.removeAttribute("src"); }
    if (video) { video.hidden = true; video.removeAttribute("src"); }
    if (link) link.setAttribute("href", "#");
  }

  function showResult(job) {
    var card = document.getElementById("resultCard");
    if (!card) return;
    var image = document.getElementById("resultImage");
    var video = document.getElementById("resultVideo");
    var link = document.getElementById("resultLink");
    var title = document.getElementById("resultTitle");
    if (image) { image.hidden = true; image.removeAttribute("src"); }
    if (video) { video.hidden = true; video.removeAttribute("src"); }
    if (link && job.file) link.setAttribute("href", job.file);
    if (title) title.textContent = job.detail || job.kind || "Generare";
    if (job.file && job.mime && job.mime.indexOf("video/") === 0 && video) {
      video.src = job.file;
      video.hidden = false;
    } else if (job.file && image) {
      image.src = job.file;
      image.hidden = false;
    }
    card.hidden = false;
    if (card.scrollIntoView) card.scrollIntoView({behavior: "smooth", block: "nearest"});
  }

  function runGenerate(payload) {
    if (generateBtn.disabled) return;
    generateBtn.disabled = true;
    generateBtn.textContent = "GENERATING…";
    if (generateNote) {
      generateNote.textContent = payload.tool === "all-in-one"
        ? "All In One: image, then a 5-15 second video, then a 3840 long-edge upscale. This can take a few minutes."
        : "Generating a real file. This can take a few seconds.";
    }
    clearResult();
    apiFetchLong("/api/generate", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload)
    }, payload.tool === "all-in-one" ? 600000 : 240000).then(function (job) {
      if (generateNote) {
        generateNote.textContent = "Done: " + (job.detail || "") + " · " + (job.credits || "") + " used.";
      }
      showResult(job);
      loadHistory();
      loadBalance();
      clearUpload();
      showToast("Generare reală finalizată.");
    }).catch(function (error) {
      if (generateNote) generateNote.textContent = error.message || "Generare a eșuat.";
      showToast(error.message || "Generare a eșuat. Nu s-au folosit credite.");
    }).finally(function () {
      generateBtn.disabled = false;
      generateBtn.textContent = currentMode === "image" ? "CREAZĂ IMAGINEA" : "SCRIE IDEEA ȘI GENEREAZĂ";
    });
  }

  function generate() {
    if (generateBtn.disabled) return;
    var prompt = document.getElementById("createPrompt");
    var value = prompt ? prompt.value.trim() : "";
    var fileInput = document.getElementById("uploadInput");
    var file = fileInput && fileInput.files && fileInput.files[0] ? fileInput.files[0] : null;
    if (!value && !file) {
      showToast("Write an idea or choose a file first.");
      return;
    }
    var tool = currentTool;
    if (!tool) {
      if (file) tool = currentMode === "image" ? "upscale-4k" : "short-clip";
      else tool = currentMode === "image" ? "image" : "short-clip";
    }
    var formatSelect = document.getElementById(currentMode === "image" ? "imageAspectSelect" : "formatSelect");
    var qualitySelect = document.getElementById(currentMode === "image" ? "imageQualitySelect" : "qualitySelect");
    var payload = {
      idea: value || (file ? (currentMode === "image" ? "Upscale the uploaded image" : "Clip from the uploaded video") : "Generare"),
      mode: currentMode,
      tool: tool,
      format: formatSelect ? formatSelect.value : "9:16 vertical",
      quality: qualitySelect ? qualitySelect.value : "High",
      length: document.getElementById("lengthSelect") ? document.getElementById("lengthSelect").value : "5 seconds"
    };
    if (activeStyle && (tool === "image" || tool === "short-clip" || tool === "clip-from-image" || tool === "all-in-one")) {
      payload.style = activeStyle;
    }
    if (file) {
      if (file.size > 12 * 1024 * 1024) {
        showToast("The file is too large. The maximum is 12 MB.");
        return;
      }
      var reader = new FileReader();
      reader.onload = function () {
        payload.image = String(reader.result);
        runGenerate(payload);
      };
      reader.onerror = function () {
        showToast("Could not read that file.");
      };
      reader.readAsDataURL(file);
      return;
    }
    runGenerate(payload);
  }

  if (generateBtn) generateBtn.addEventListener("click", generate);

  var createPromptForm = document.getElementById("createPromptForm");
  if (createPromptForm) {
    createPromptForm.addEventListener("submit", function (event) {
      event.preventDefault();
      generate();
    });
  }

  var uploadInput = document.getElementById("uploadInput");
  if (uploadInput) {
    uploadInput.addEventListener("change", function () {
      var file = uploadInput.files && uploadInput.files[0];
      var text = document.getElementById("uploadText");
      var sub = document.getElementById("uploadSub");
      var clear = document.getElementById("clearUpload");
      if (!file) return;
      if (text) {
        text.textContent = file.name.length > 34 ? file.name.slice(0, 31) + "..." : file.name;
      }
      if (sub) {
        var kind = file.type.indexOf("video/") === 0 ? "Video ready" : "Image ready";
        sub.textContent = kind + " · " + Math.max(1, Math.round(file.size / 1024)) + " KB";
      }
      if (clear) clear.hidden = false;
    });
  }
  var uploadBtn = document.getElementById("uploadBtn");
  if (uploadBtn) uploadBtn.addEventListener("click", function () { if (uploadInput) uploadInput.click(); });
  var clearUploadButton = document.getElementById("clearUpload");
  if (clearUploadButton) clearUploadButton.addEventListener("click", clearUpload);

  // Create mode and info tabs
  var modeButtons = document.querySelectorAll(".mode");
  var videoOptions = document.getElementById("videoOptions");
  var imageOptions = document.getElementById("imageOptions");

  function setMode(mode) {
    currentMode = mode === "image" ? "image" : "video";
    currentTool = null;
    modeButtons.forEach(function (button) {
      var active = (button.dataset.mode || "video") === currentMode;
      button.classList.toggle("active", active);
      button.setAttribute("aria-selected", active ? "true" : "false");
    });
    var isImage = currentMode === "image";
    if (videoOptions) videoOptions.hidden = isImage;
    if (imageOptions) imageOptions.hidden = !isImage;
    if (generateBtn) generateBtn.textContent = isImage ? "CREAZĂ IMAGINEA" : "SCRIE IDEEA ȘI GENEREAZĂ";
    if (generateNote) generateNote.textContent = "Describe an idea or choose a file, then generate.";
    var hint = document.getElementById("createPromptHint");
    if (hint) hint.textContent = isImage ? "Imagine" : "Video";
    var videoCost = document.getElementById("videoCost");
    if (videoCost) videoCost.textContent = "3 credits";
    var imageCost = document.getElementById("imageCost");
    if (imageCost) imageCost.textContent = "2 credits";
  }

  modeButtons.forEach(function (button) {
    button.addEventListener("click", function () { setMode(button.dataset.mode || "video"); });
  });

  var createTabs = document.querySelectorAll(".tab");
  var paneHistory = document.getElementById("paneHistory");
  var paneHow = document.getElementById("paneHow");
  createTabs.forEach(function (tab) {
    tab.addEventListener("click", function () {
      createTabs.forEach(function (item) {
        item.classList.remove("active");
        item.setAttribute("aria-selected", "false");
      });
      tab.classList.add("active");
      tab.setAttribute("aria-selected", "true");
      var showHow = tab.dataset.view === "how";
      if (paneHistory) paneHistory.hidden = showHow;
      if (paneHow) paneHow.hidden = !showHow;
    });
  });

  // Chat
  var chatForm = document.getElementById("chatForm");
  var chatInput = document.getElementById("chatInput");
  var chatScroll = document.getElementById("chatScroll");
  var chatHistory = [];
  function addChatMsg(who, text) {
    if (!chatScroll) return;
    var row = document.createElement("div");
    row.className = "msg " + (who === "Tu" ? "user" : "bot");
    var label = document.createElement("span");
    label.className = "who";
    label.textContent = who;
    row.appendChild(label);
    row.appendChild(document.createTextNode(text));
    chatScroll.appendChild(row);
    chatScroll.scrollTop = chatScroll.scrollHeight;
  }
  if (chatForm) {
    chatForm.addEventListener("submit", function (event) {
      event.preventDefault();
      var value = chatInput ? chatInput.value.trim() : "";
      if (!value) return;
      addChatMsg("Tu", value);
      chatHistory.push({role: "user", content: value});
      chatInput.value = "";
      showToast("Aștept răspunsul...");
      apiFetchLong("/api/chat", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({message: value, history: chatHistory.slice(-20)})
      }, 90000).then(function (data) {
        var reply = data && data.reply ? data.reply : "The backend returned an empty reply.";
        chatHistory.push({role: "assistant", content: reply});
        addChatMsg("Viralio", reply);
      }).catch(function (error) {
        var msg = (error && error.message) || "unknown error";
        addChatMsg("Viralio", "The chat backend is unavailable: " + msg);
      });
    });
  }

  // Style selection
  var styleCards = Array.prototype.slice.call(document.querySelectorAll(".style-card"));
  var previewName = document.getElementById("previewName");
  function updateActiveStyleBadge() {
    var badge = document.getElementById("activeStyleBadge");
    if (!badge) return;
    if (activeStyle) {
      badge.hidden = false;
      badge.textContent = "Stil: " + activeStyle;
    } else {
      badge.hidden = true;
      badge.textContent = "";
    }
  }
  function selectStyle(name) {
    activeStyle = name || "";
    styleCards.forEach(function (item) { item.classList.toggle("selected", (item.dataset.style || "") === activeStyle); });
    if (previewName) previewName.textContent = activeStyle || "Niciun stil";
    updateActiveStyleBadge();
  }
  styleCards.forEach(function (card) {
    card.addEventListener("click", function () {
      selectStyle(card.dataset.style || "");
      showToast("Stil selectat: " + (card.dataset.style || "Style") + ".");
    });
  });
  var useStyleBtn = document.getElementById("useStyleBtn");
  if (useStyleBtn) useStyleBtn.addEventListener("click", function () {
    if (!activeStyle) { showToast("Alege mai întâi un stil."); return; }
    updateActiveStyleBadge();
    showView("create");
    showToast("Stilul \"" + activeStyle + "\" va fi folosit la generare.");
  });
  var clearStyleBtn = document.getElementById("clearStyleBtn");
  if (clearStyleBtn) clearStyleBtn.addEventListener("click", function () {
    selectStyle("");
    showToast("Stilul a fost șters.");
  });

  // Pricing
  function getSelectedPlan() {
    var checked = document.querySelector('input[name="planChoice"]:checked');
    return checked ? checked.value : selectedPlan || "pro";
  }
  function syncPlanUi() {
    selectedPlan = getSelectedPlan();
    var link = document.getElementById("checkoutPlanLink");
    if (link) link.setAttribute("href", "/checkout?plan=" + encodeURIComponent(selectedPlan));
    var btn = document.getElementById("choosePlan");
    if (btn) btn.textContent = "Continuă la checkout (" + selectedPlan + ", neconfigurat)";
  }
  Array.prototype.forEach.call(document.querySelectorAll('input[name="planChoice"]'), function (input) {
    input.addEventListener("change", syncPlanUi);
  });
  syncPlanUi();

  var upgradeButtons = document.querySelectorAll("#upgradeTop, #upgradeDrawer, #upgradeSub1, #upgradeSub2, #upgradeSub3, #upgradeSub4, #pricingPill");
  upgradeButtons.forEach(function (button) {
    button.addEventListener("click", openModal);
  });
  var explorePricingBtn = document.getElementById("explorePricingBtn");
  if (explorePricingBtn) explorePricingBtn.addEventListener("click", openModal);

  var closePricing = document.getElementById("closePricing");
  if (closePricing) closePricing.addEventListener("click", closeModal);

  if (modal) {
    modal.addEventListener("click", function (event) {
      if (event.target === modal) closeModal();
    });
  }

  var choosePlan = document.getElementById("choosePlan");
  if (choosePlan) {
    choosePlan.addEventListener("click", function () {
      selectedPlan = getSelectedPlan();
      closeModal();
      window.location.href = "/checkout?plan=" + encodeURIComponent(selectedPlan);
    });
  }

  // Tool details
  var toolModal = document.getElementById("toolModal");
  var toolTitle = document.getElementById("toolTitle");
  var toolDesc = document.getElementById("toolDesc");
  var toolFeatures = document.getElementById("toolFeatures");
  var toolCredits = document.getElementById("toolCredits");
  var toolStat = document.getElementById("toolStat");
  var toolData = {
    "remove-background": {
      name: "Remove background",
      desc: "Elimină fondul dintr-o imagine și lasă un fundal transparent.",
      features: ["Real U2-Net model (local)", "Export transparent PNG", "Needs rembg installed"],
      credits: "2 credits",
      implemented: true,
      reason: "Local rembg U2-Net model."
    },
    "upscale-4k": {
      name: "Upscale to 4K",
      desc: "Crește rezoluția unei imagini sau a unui clip până la 4K.",
      features: ["High-quality resize", "Raport de aspect păstrat", "Export 4K"],
      credits: "3 credits",
      implemented: true,
      reason: "Local ffmpeg Lanczos resize."
    },
    subtitles: {
      name: "Remove burned-in subtitles",
      desc: "Curăță o zonă fixă din video (implicit banda de jos), fără detecție automată.",
      features: ["Fixed bottom band by default", "Custom regions via API", "No automatic text detection"],
      credits: "3 credits",
      implemented: true,
      reason: "Limited: ffmpeg delogo on a fixed area; automatic text detection is not available."
    },
    image: {
      name: "Image",
      desc: "Generează imagini din text sau dintr-o poză.",
      features: ["Text to image", "Aspect ratios", "Export JPG"],
      credits: "2 credits",
      implemented: true,
      reason: "Pollinations text-to-image."
    },
    "short-clip": {
      name: "Short clip",
      desc: "Creează un Reel scurt dintr-un video mai lung.",
      features: ["Trim a clip", "9:16 or 16:9", "Export MP4"],
      credits: "3 credits",
      implemented: true,
      reason: "Local ffmpeg trim and scale."
    },
    "clip-from-image": {
      name: "Clip from your image",
      desc: "Transformă o poză într-un clip animat.",
      features: ["Camera motion", "5-10 seconds", "Export MP4"],
      credits: "4 credits",
      implemented: true,
      reason: "Local ffmpeg zoompan from a still image."
    },
    "clips-long": {
      name: "Clips from long videos",
      desc: "Extrage clipuri scurte din video-uri lungi.",
      features: ["Trim from a long video", "9:16 or 16:9", "Export MP4"],
      stat: "1:24:07 · 1 tool",
      credits: "3 credits",
      implemented: true,
      reason: "Local ffmpeg trim and scale."
    },
    "all-in-one": {
      name: "All In One",
      desc: "Text or an image → generate an image → make a 5-15 second video → upscale it to a 3840 long edge.",
      features: ["Image generation", "5-15 second video from the image", "3840 long edge upscale"],
      stat: "3 steps",
      credits: "8 credits",
      implemented: true,
      reason: "Three real steps: image, video, 4K upscale."
    }
  };

  function renderHistory(items) {
    if (!historyList) return;
    historyList.innerHTML = "";
    var list = Array.isArray(items) ? items : [];
    if (!list.length) {
      var empty = document.createElement("p");
      empty.className = "fine center";
      empty.textContent = "Niciun generat încă. Creează primul fișier real.";
      historyList.appendChild(empty);
      return;
    }
    list.forEach(function (item) {
      if (!item) return;
      var button = document.createElement("button");
      button.type = "button";
      button.className = "history-item";
      if (item.file) {
        button.addEventListener("click", function () { window.open(item.file, "_blank"); });
      }
      var thumb = document.createElement("span");
      thumb.className = "history-thumb " + (item.mode === "image" ? "image-thumb" : "video-thumb");
      thumb.setAttribute("aria-hidden", "true");
      if (item.file && item.mode === "image") {
        var image = document.createElement("img");
        image.src = item.file;
        image.alt = "";
        image.style.width = "100%";
        image.style.height = "100%";
        image.style.objectFit = "cover";
        image.style.borderRadius = "12px";
        thumb.appendChild(image);
      } else {
        thumb.textContent = item.mode === "image" ? "IMG" : "\u25B6";
      }
      var copy = document.createElement("span");
      copy.className = "history-copy";
      var title = document.createElement("strong");
      title.textContent = item.title || "Generare";
      copy.appendChild(title);
      var detail = document.createElement("span");
      detail.textContent = item.detail || (item.mode === "image" ? "Imagine" : "Video");
      copy.appendChild(detail);
      var tag = document.createElement("span");
      tag.className = "history-tag";
      tag.textContent = item.credits || "\u2014";
      button.appendChild(thumb);
      button.appendChild(copy);
      button.appendChild(tag);
      historyList.appendChild(button);
    });
  }

  function loadHistory() {
    apiFetch("/api/history").then(function (data) {
      if (data && Array.isArray(data.history)) renderHistory(data.history);
      else renderHistory([]);
    }).catch(function () {
      renderHistory([]);
      var note = document.getElementById("generateNote");
      if (note) note.textContent = "Backend offline. Start the backend and reload the page.";
    });
  }

  function loadTools() {
    apiFetch("/api/tools").then(function (data) {
      if (!data || !Array.isArray(data.tools)) return;
      data.tools.forEach(function (tool) {
        if (!tool || !tool.key || !toolData[tool.key]) return;
        var current = toolData[tool.key];
        toolData[tool.key] = {
          name: tool.name || current.name,
          desc: tool.desc || current.desc,
          features: tool.features || current.features,
          credits: tool.credits || current.credits,
          stat: tool.stat || "",
          implemented: typeof tool.implemented === "boolean" ? tool.implemented : !!current.implemented,
          reason: tool.reason || current.reason || ""
        };
      });
    }).catch(function () {});
  }

  function loadBackendStatus() {
    var text = document.getElementById("backendStatusText");
    var status = document.getElementById("backendStatus");
    var dot = document.getElementById("backendStatusDot");
    if (!text) return;
    apiFetch("/api/health").then(function (data) {
      if (data && data.status === "ok") {
        text.textContent = data.demo === false ? "Backend: online (real)" : "Backend: online (demo)";
        if (status) status.classList.add("is-online");
        if (dot) dot.setAttribute("title", "API online");
      } else {
        text.textContent = "Backend: unavailable";
        if (status) status.classList.remove("is-online");
      }
    }).catch(function () {
      text.textContent = "Backend: offline";
      if (status) status.classList.remove("is-online");
    });
  }

  function loadBalance() {
    apiFetch("/api/balance").then(function (data) {
      var credits = document.getElementById("creditText");
      if (credits && data && typeof data.credits === "number") credits.textContent = String(data.credits);
    }).catch(function () {});
  }

  function openTool(key) {
    var detail = toolData[key];
    if (!detail || !toolModal) return;
    activeToolKey = key;
    toolTitle.textContent = detail.name;
    toolDesc.textContent = detail.desc;
    toolFeatures.innerHTML = "";
    detail.features.forEach(function (item) {
      var li = document.createElement("li");
      li.textContent = item;
      toolFeatures.appendChild(li);
    });
    toolCredits.textContent = detail.credits;
    toolStat.textContent = detail.stat || "—";
    var status = document.getElementById("toolStatus");
    if (status) {
      status.textContent = detail.implemented
        ? "Disponibil în Crează. Adaugă o idee sau un fișier, apoi generează."
        : "Încă nu este disponibil: " + (detail.reason || "Această versiune nu include acest lucru.");
    }
    if (useTool) useTool.disabled = !detail.implemented;
    toolModal.hidden = false;
    var close = document.getElementById("closeTool");
    if (close) close.focus();
  }
  document.addEventListener("click", function (event) {
    var toolTrigger = event.target.closest("[data-tool]");
    if (!toolTrigger) return;
    event.preventDefault();
    openTool(toolTrigger.dataset.tool);
  });

  // Model picker from Explore
  document.addEventListener("click", function (event) {
    var btn = event.target.closest("[data-model-kind][data-model-value]");
    if (!btn) return;
    event.preventDefault();
    var kind = btn.dataset.modelKind;
    var value = btn.dataset.modelValue;
    setMode(kind === "image" ? "image" : "video");
    var select = document.getElementById(kind === "image" ? "imageModelSelect" : "modelSelect");
    if (select) {
      var found = false;
      Array.prototype.forEach.call(select.options, function (opt) {
        if (opt.value === value || opt.textContent.trim() === value) { select.value = opt.value; found = true; }
      });
      if (!found) {
        // keep closest existing option; do not lie about unsupported model
        showToast("Modelul \"" + value + "\" nu este disponibil direct aici; am selectat cel mai apropiat model disponibil.");
      } else {
        showToast("Model selectat: " + value + ".");
      }
    }
    showView("create");
  });
  var closeTool = document.getElementById("closeTool");
  if (closeTool) closeTool.addEventListener("click", function () { if (toolModal) toolModal.hidden = true; });
  var useTool = document.getElementById("useTool");
  if (useTool) useTool.addEventListener("click", function () {
    if (!activeToolKey || !toolData[activeToolKey] || !toolData[activeToolKey].implemented) {
      showToast("This tool is not available yet.");
      return;
    }
    var key = activeToolKey;
    if (toolModal) toolModal.hidden = true;
    setMode(key === "image" || key === "upscale-4k" || key === "remove-background" ? "image" : "video");
    currentTool = key;
    showView("create");
    var costEl = document.getElementById(currentMode === "image" ? "imageCost" : "videoCost");
    if (costEl) costEl.textContent = toolData[key].credits;
    var note = document.getElementById("generateNote");
    if (note) note.textContent = "Tool: " + toolData[key].name + " · " + toolData[key].credits + ". Add an idea or a file, then generate.";
    var prompt = document.getElementById("createPrompt");
    if (prompt) prompt.focus();
  });
  if (toolModal) {
    toolModal.addEventListener("click", function (event) {
      if (event.target === toolModal) toolModal.hidden = true;
    });
  }

  var accountModal = document.getElementById("accountModal");
  var accountForm = document.getElementById("accountForm");
  var accountEmail = document.getElementById("accountEmail");
  var accountPassword = document.getElementById("accountPassword");
  var accountMsg = document.getElementById("accountMsg");
  var accountReset = document.getElementById("accountReset");
  var resetEmail = document.getElementById("resetEmail");
  var resetMsg = document.getElementById("resetMsg");
  var verifyPanel = document.getElementById("verifyPanel");
  var resendVerification = document.getElementById("resendVerification");
  var resendVerificationLogged = document.getElementById("resendVerificationLogged");
  var forgotPassword = document.getElementById("forgotPassword");
  var sendReset = document.getElementById("sendReset");
  var currentAccountEmail = "";
  var accountLoggedIn = document.getElementById("accountLoggedIn");
  var accountLoggedText = document.getElementById("accountLoggedText");
  var accountTab = "login";

  function accountLocalName(email) {
    return email ? email.split("@")[0] : "Guest";
  }

  function renderAccount(data) {
    var user = data || {};
    var logged = !!user.logged_in;
    if (logged) currentAccountEmail = user.email || "";
    else currentAccountEmail = "";
    var credits = typeof user.credits === "number" ? user.credits : 0;
    var displayName = (user.display_name || "").trim();
    var name = logged ? (displayName || accountLocalName(user.email)) : "Guest";
    var drawerName = document.getElementById("drawerName");
    var drawerCredits = document.getElementById("drawerCredits");
    var drawerAvatar = document.getElementById("drawerAvatar");
    var role = document.getElementById("accountRole");
    var cardName = document.getElementById("accountName");
    var creditText = document.getElementById("creditText");
    var sub = document.getElementById("accountSub");
    if (drawerName) drawerName.textContent = name;
    if (drawerCredits) drawerCredits.textContent = credits + " credits";
    if (drawerAvatar) drawerAvatar.textContent = logged ? name.charAt(0).toUpperCase() : "G";
    if (role) role.textContent = logged ? "Signed in" : "Guest profile";
    if (cardName) cardName.textContent = name;
    if (creditText) creditText.textContent = String(credits);
    if (accountLoggedIn) accountLoggedIn.hidden = !logged;
    if (accountForm) accountForm.hidden = logged;
    if (sub) sub.textContent = logged ? "Esti conectat cu " + user.email + "." : "Intră cu un cont existent sau creează unul nou.";
    if (accountLoggedText && logged) accountLoggedText.textContent = (displayName ? displayName + " · " : "") + user.email + " · " + credits + " credits";
    var showVerify = logged && user.verified === false;
    if (verifyPanel) verifyPanel.hidden = !showVerify;
    if (resendVerification) resendVerification.hidden = !showVerify;
    if (resendVerificationLogged) resendVerificationLogged.hidden = !showVerify;
    var badge = document.getElementById("accountVerifyBadge");
    if (badge) {
      if (logged) { badge.hidden = false; badge.textContent = user.verified === false ? "Email neverificat — unele acțiuni pot fi blocate." : "Email verificat."; }
      else { badge.hidden = true; badge.textContent = ""; }
    }
    var nameInput = document.getElementById("profileDisplayName");
    if (nameInput && logged && document.activeElement !== nameInput) nameInput.value = displayName;
    if (nameInput && !logged) nameInput.value = "";
  }

  function loadAccount() {
    apiFetch("/api/me")
      .then(function (data) {
        renderAccount(data);
        loadHistory();
      })
      .catch(function () {
        renderAccount({logged_in: false, credits: 0, history: []});
      });
  }

  function setAccountTab(tab) {
    accountTab = tab;
    Array.prototype.forEach.call(document.querySelectorAll("[data-account-tab]"), function (button) {
      button.classList.toggle("active", button.dataset.accountTab === tab);
    });
    var isReset = tab === "reset";
    if (accountForm) accountForm.hidden = isReset;
    if (accountReset) accountReset.hidden = !isReset;
    if (accountLoggedIn) accountLoggedIn.hidden = true;
    if (accountSubmit) accountSubmit.textContent = tab === "signup" ? "Creează cont" : tab === "reset" ? "" : "Intră";
    if (accountPassword) accountPassword.autocomplete = tab === "signup" ? "new-password" : "current-password";
    if (accountMsg) accountMsg.textContent = "";
    if (resetMsg) resetMsg.textContent = "";
  }

  function openAccountModal() {
    if (!accountModal) return;
    accountModal.hidden = false;
    if (accountEmail) accountEmail.focus();
  }

  function closeAccountModal() {
    if (accountModal) accountModal.hidden = true;
  }

  // Prompt from photo (FREE)
  var promptFromPhotoBtn = document.getElementById("promptFromPhotoBtn");
  function runPromptFromPhoto() {
    var fileInput = document.getElementById("uploadInput");
    var file = fileInput && fileInput.files && fileInput.files[0] ? fileInput.files[0] : null;
    if (!file) { showToast("Alege mai întâi o imagine."); return; }
    if (file.type.indexOf("image/") !== 0) { showToast("Prompt from photo funcționează doar cu o imagine."); return; }
    if (file.size > 12 * 1024 * 1024) { showToast("Imaginea este prea mare (max 12 MB)."); return; }
    var btn = document.getElementById("promptFromPhotoBtn");
    if (btn) { btn.disabled = true; btn.textContent = "Se generează promptul…"; }
    var reader = new FileReader();
    reader.onload = function () {
      apiFetchLong("/api/prompt-from-photo", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({image: String(reader.result)})
      }, 60000).then(function (data) {
        var prompt = data && data.prompt ? String(data.prompt) : "";
        if (!prompt) throw new Error("Nu am primit un prompt.");
        var createPrompt = document.getElementById("createPrompt");
        if (createPrompt) createPrompt.value = prompt;
        showToast("Prompt generat din poză. Poți edita și genera.");
      }).catch(function (err) {
        showToast((err && err.message) || "Nu am putut genera promptul din poză.");
      }).finally(function () {
        if (btn) { btn.disabled = false; btn.textContent = "Prompt from photo (FREE)"; }
      });
    };
    reader.onerror = function () { if (btn) { btn.disabled = false; btn.textContent = "Prompt from photo (FREE)"; } showToast("Nu am putut citi fișierul."); };
    reader.readAsDataURL(file);
  }
  if (promptFromPhotoBtn) promptFromPhotoBtn.addEventListener("click", runPromptFromPhoto);
  var drawerPromptFromPhoto = document.getElementById("drawerPromptFromPhoto");
  if (drawerPromptFromPhoto) drawerPromptFromPhoto.addEventListener("click", function () { closeDrawer(true); showView("create"); showToast("Încarcă o imagine, apoi apasă Prompt from photo (FREE)."); var up = document.getElementById("uploadInput"); if (up) up.click(); });

  // Drawer info modals (real backend status)
  function ensureInfoModal() {
    var m = document.getElementById("infoModal");
    if (m) return m;
    m = document.createElement("div");
    m.id = "infoModal"; m.className = "modal"; m.hidden = true;
    m.innerHTML = '<div class="modal-card" role="dialog" aria-modal="true" aria-labelledby="infoModalTitle">'
      + '<div class="modal-head"><h2 id="infoModalTitle">Info</h2><button class="icon-btn" id="closeInfoModal" type="button" aria-label="Închide"><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>'
      + '<div id="infoModalBody" class="modal-text"></div></div>';
    document.body.appendChild(m);
    m.addEventListener("click", function (e) { if (e.target === m) m.hidden = true; });
    m.querySelector("#closeInfoModal").addEventListener("click", function () { m.hidden = true; });
    return m;
  }
  function openInfoModal(title, bodyHtml) {
    var m = ensureInfoModal();
    m.querySelector("#infoModalTitle").textContent = title;
    var b = m.querySelector("#infoModalBody");
    b.innerHTML = bodyHtml;
    m.hidden = false;
  }
  function escapeHtml(str) { return String(str || "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;"); }
  function showBackendInfo(kind) {
    Promise.all([
      apiFetch("/api/health").catch(function (e) { return {error: e.message}; }),
      apiFetch("/api/tools").catch(function (e) { return {error: e.message, tools: []}; })
    ]).then(function (res) {
      var health = res[0] || {};
      var tools = (res[1] && res[1].tools) || [];
      if (kind === "notifications") {
        var lines = [];
        lines.push("<p><strong>Status backend:</strong> " + escapeHtml(health.status || health.error || "necunoscut") + "</p>");
        lines.push("<p><strong>Bază de date:</strong> " + escapeHtml(health.database || "necunoscut") + "</p>");
        lines.push("<p><strong>Generare imagine:</strong> " + escapeHtml((health.image && health.image.provider) || "necunoscut") + "</p>");
        lines.push("<p><strong>Video AI:</strong> " + escapeHtml((health.ai_video && (health.ai_video.provider || (health.ai_video.configured ? "configurat" : "local fallback"))) || "local fallback") + "</p>");
        lines.push("<p><strong>Email:</strong> " + escapeHtml((health.email && health.email.provider) || "necunoscut") + "</p>");
        openInfoModal("Notificări / Status", lines.join(""));
      } else if (kind === "help") {
        var h = "<p>Asta e o versiune reală, dar cu limite oneste.</p><ul>";
        h += "<li><strong>Generare:</strong> scrie o idee în Create și apasă Generate. Creditele se folosesc după lucrare reușită.</li>";
        h += "<li><strong>Prompt from photo:</strong> încarcă o imagine în Create, apoi apasă „Prompt from photo (FREE)”.</li>";
        h += "<li><strong>Checkout:</strong> nu este configurat; nu se colectează carduri și nu se face nicio plată.</li>";
        h += "<li><strong>Legal:</strong> paginile Termeni/Confidențialitate/Cookie sunt șabloane de revizuire.</li>";
        h += "</ul>";
        openInfoModal("Ajutor", h);
      } else {
        var w = "<p><strong>Ce funcționează acum</strong></p><ul>";
        tools.slice(0, 12).forEach(function (t) { w += "<li><strong>" + escapeHtml(t.name) + "</strong> — " + escapeHtml(t.desc || "") + (t.implemented === false ? " (indisponibil)" : "") + "</li>"; });
        if (!tools.length) w += "<li>Nu am putut încărca lista de unelte.</li>";
        w += "</ul><p class=\"fine\">Stare: " + escapeHtml(health.status || health.error || "necunoscut") + "</p>";
        openInfoModal("Ce e nou / Capabilități", w);
      }
    });
  }
  function wireInfoButton(id, kind, titleFallback) {
    var el = document.getElementById(id);
    if (el) el.addEventListener("click", function (e) { e.preventDefault(); closeDrawer(true); if (kind === "pricing") { openModal(); return; } showBackendInfo(kind); });
  }
  wireInfoButton("drawerNotifications", "notifications");
  wireInfoButton("drawerHelp", "help");
  wireInfoButton("drawerWhatsNew", "whatsnew");
  wireInfoButton("drawerMcpInfo", "help");
  wireInfoButton("exploreHelpInfo", "help");
  wireInfoButton("exploreWhatsNewInfo", "whatsnew");
  wireInfoButton("exploreBlogInfo", "whatsnew");
  wireInfoButton("exploreCourseInfo", "help");
  wireInfoButton("exploreMcpInfo", "help");
  var exploreVoiceInfo = document.getElementById("exploreVoiceInfo");
  if (exploreVoiceInfo) exploreVoiceInfo.addEventListener("click", function () { openInfoModal("Voice Studio PRO", "<p>Vocea nu este încă conectată în această versiune. Poți folosi Chat/Agent pentru text și Create pentru imagine/video.</p>"); });
  var exploreAudioInfo = document.getElementById("exploreAudioInfo");
  if (exploreAudioInfo) exploreAudioInfo.addEventListener("click", function () { openInfoModal("Audio Slicer AI", "<p>Tăierea audio nu este încă conectată în această versiune. Pentru clipuri video, folosește „Clips from long videos”.</p>"); });
  var exploreYtInfo = document.getElementById("exploreYtInfo");
  if (exploreYtInfo) exploreYtInfo.addEventListener("click", function () { openInfoModal("YT Downloader", "<p>Descărcarea de pe YouTube nu este conectată în această versiune. Poți încărca propriul fișier video în Create.</p>"); });

  var installAppBtn = document.getElementById("installAppBtn");
  if (installAppBtn) installAppBtn.addEventListener("click", function () {
    openInfoModal("Instalează Viralio", "<p>Pentru a adăuga pe ecranul principal: deschide meniul browserului și alege <strong>Add to Home Screen</strong> / <strong>Adaugă pe ecranul principal</strong>.</p><p class=\"fine\">Disponibilitatea depinde de browser și de sistem.</p>");
  });

  loadTools();
  loadAccount();
  loadBalance();
  loadBackendStatus();

  var accountDrawerBtn = document.getElementById("accountDrawerBtn");
  var accountCardBtn = document.getElementById("accountCardBtn");
  if (accountDrawerBtn) accountDrawerBtn.addEventListener("click", openAccountModal);
  if (accountCardBtn) accountCardBtn.addEventListener("click", openAccountModal);
  var closeAccount = document.getElementById("closeAccount");
  if (closeAccount) closeAccount.addEventListener("click", closeAccountModal);
  if (accountModal) {
    accountModal.addEventListener("click", function (event) {
      if (event.target === accountModal) closeAccountModal();
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !accountModal.hidden) closeAccountModal();
    });
  }
  Array.prototype.forEach.call(document.querySelectorAll("[data-account-tab]"), function (button) {
    button.addEventListener("click", function () { setAccountTab(button.dataset.accountTab); });
  });
  if (accountForm) {
    accountForm.addEventListener("submit", function (event) {
      event.preventDefault();
      if (accountMsg) accountMsg.textContent = "";
      var path = accountTab === "signup" ? "/api/signup" : "/api/login";
      apiFetch(path, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({email: accountEmail.value, password: accountPassword.value}),
      })
        .then(function (data) {
          if (data.logged_in) {
            renderAccount(data);
            showToast("Cont activat.");
          } else {
            renderAccount({logged_in: false, credits: 0, history: []});
            if (verifyPanel) verifyPanel.hidden = false;
            if (accountMsg) {
              accountMsg.textContent =
                data.message || (data.verification_sent === false
                  ? "Cont creat, dar emailul de verificare nu a putut fi trimis. Intră și cere o verificare nouă."
                  : "Cont creat. Verifică emailul pentru a continua.");
            }
          }
          loadHistory();
        })
        .catch(function (error) {
          var message = error.message || "Login failed.";
          var data = error.data || {};
          if (data.error === "email_not_verified") {
            if (verifyPanel) verifyPanel.hidden = false;
            message = data.message || "Confirmă emailul pentru a continua.";
          } else if (data.message) {
            message = data.message;
          }
          if (accountMsg) accountMsg.textContent = message;
        });
    });
  }
  var transferGuest = document.getElementById("transferGuest");
  if (transferGuest) {
    transferGuest.addEventListener("click", function () {
      apiFetch("/api/account/transfer", {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"})
        .then(function (data) {
          renderAccount(data);
          loadHistory();
          showToast("Creditul și istoricul au fost transferați.");
        })
        .catch(function (error) {
          if (accountMsg) accountMsg.textContent = error.message || "Transfer failed.";
        });
    });
  }
  var logoutAccount = document.getElementById("logoutAccount");
  if (logoutAccount) {
    logoutAccount.addEventListener("click", function () {
      apiFetch("/api/logout", {method: "POST"})
        .then(function () {
          renderAccount({logged_in: false, credits: 0, history: []});
          loadHistory();
          loadBalance();
          closeAccountModal();
          showToast("Deconectat.");
        })
        .catch(function () {});
    });
  }

  function requestVerification() {
    var email = currentAccountEmail || (accountEmail && accountEmail.value) || "";
    if (!email) {
      if (accountMsg) accountMsg.textContent = "Adaugă emailul mai întâi.";
      return;
    }
    if (accountMsg) accountMsg.textContent = "";
    apiFetch("/api/resend-verification", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({email: email}),
    })
      .then(function (data) {
        if (verifyPanel) verifyPanel.hidden = true;
        if (accountMsg) accountMsg.textContent = data.message || "Verificarea a fost trimisă.";
      })
      .catch(function (error) {
        if (accountMsg) accountMsg.textContent = error.message || "Trimiterea a eșuat.";
      });
  }

  if (resendVerification) resendVerification.addEventListener("click", requestVerification);
  if (resendVerificationLogged) resendVerificationLogged.addEventListener("click", requestVerification);
  if (forgotPassword) {
    forgotPassword.addEventListener("click", function () {
      setAccountTab("reset");
      if (resetEmail && accountEmail) resetEmail.value = accountEmail.value;
    });
  }
  if (sendReset) {
    sendReset.addEventListener("click", function () {
      if (resetMsg) resetMsg.textContent = "";
      apiFetch("/api/forgot-password", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({email: resetEmail.value}),
      })
        .then(function (data) {
          if (resetMsg) resetMsg.textContent = data.message || "Verifică inboxul pentru un link de resetare.";
        })
        .catch(function (error) {
          if (resetMsg) resetMsg.textContent = (error && (error.message || (error.data && error.data.message))) || "Cererea a eșuat.";
        });
    });
  }

  // Profile save
  var saveProfileBtn = document.getElementById("saveProfileBtn");
  if (saveProfileBtn) {
    saveProfileBtn.addEventListener("click", function () {
      var name = (document.getElementById("profileDisplayName") || {}).value || "";
      saveProfileBtn.disabled = true;
      apiFetch("/api/account/profile", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({display_name: name.trim()})
      }).then(function (data) {
        if (accountMsg) accountMsg.textContent = "Profil salvat.";
        renderAccount(Object.assign({logged_in: true, email: currentAccountEmail}, data));
        showToast("Profil salvat.");
      }).catch(function (err) {
        var msg = (err && err.data && (err.data.message || err.data.error)) || (err && err.message) || "Nu am putut salva profilul.";
        if (err && err.status === 404) msg = "Profilul nu este disponibil pe acest backend încă.";
        if (accountMsg) accountMsg.textContent = msg;
      }).finally(function () { saveProfileBtn.disabled = false; });
    });
  }

  // Change password
  var changePasswordBtn = document.getElementById("changePasswordBtn");
  if (changePasswordBtn) {
    changePasswordBtn.addEventListener("click", function () {
      var current = (document.getElementById("currentPasswordInput") || {}).value || "";
      var next = (document.getElementById("newPasswordInput") || {}).value || "";
      if (!current || !next) { if (accountMsg) accountMsg.textContent = "Completează parola curentă și parola nouă."; return; }
      changePasswordBtn.disabled = true;
      apiFetch("/api/account/change-password", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({current_password: current, new_password: next})
      }).then(function (data) {
        if (accountMsg) accountMsg.textContent = (data && data.message) || "Parola a fost schimbată.";
        var c = document.getElementById("currentPasswordInput");
        var n = document.getElementById("newPasswordInput");
        if (c) c.value = "";
        if (n) n.value = "";
        showToast("Parola a fost schimbată.");
      }).catch(function (err) {
        var msg = (err && err.data && (err.data.message || err.data.error)) || (err && err.message) || "Nu am putut schimba parola.";
        if (err && err.status === 404) msg = "Schimbarea parolei nu este disponibilă pe acest backend încă.";
        if (accountMsg) accountMsg.textContent = msg;
      }).finally(function () { changePasswordBtn.disabled = false; });
    });
  }

  // Ledger
  var toggleLedgerBtn = document.getElementById("toggleLedgerBtn");
  var ledgerPanel = document.getElementById("ledgerPanel");
  function renderLedger(items) {
    if (!ledgerPanel) return;
    ledgerPanel.innerHTML = "";
    if (!items || !items.length) {
      var p = document.createElement("p");
      p.className = "fine";
      p.textContent = "Nu există intrări în registru.";
      ledgerPanel.appendChild(p);
      return;
    }
    var list = document.createElement("ul");
    list.className = "ledger-list";
    items.slice(0, 20).forEach(function (item) {
      var li = document.createElement("li");
      var when = item.created_at || item.time || "";
      var delta = (typeof item.delta === "number" ? (item.delta > 0 ? "+" : "") + item.delta : (item.amount || ""));
      var reason = item.reason || item.type || "entry";
      li.textContent = when + " · " + reason + " · " + delta + " credits";
      list.appendChild(li);
    });
    ledgerPanel.appendChild(list);
  }
  if (toggleLedgerBtn) {
    toggleLedgerBtn.addEventListener("click", function () {
      if (!ledgerPanel) return;
      if (!ledgerPanel.hidden) { ledgerPanel.hidden = true; toggleLedgerBtn.textContent = "Arată registrul de credite"; return; }
      toggleLedgerBtn.disabled = true;
      apiFetch("/api/account/ledger").then(function (data) {
        var items = (data && (data.ledger || data.items || data.entries)) || [];
        renderLedger(items);
        ledgerPanel.hidden = false;
        toggleLedgerBtn.textContent = "Ascunde registrul de credite";
      }).catch(function (err) {
        var msg = (err && err.data && (err.data.message || err.data.error)) || (err && err.message) || "Nu am putut încărca registrul.";
        if (err && err.status === 404) msg = "Registrul de credite nu este disponibil pe acest backend încă.";
        if (accountMsg) accountMsg.textContent = msg;
      }).finally(function () { toggleLedgerBtn.disabled = false; });
    });
  }
})();
