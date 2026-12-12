(function () {
  "use strict";

  var checkout = window.ViralioCheckout;
  if (!checkout) return;

  var params = new URLSearchParams(window.location.search);
  var requested = (params.get("plan") || "pro").toLowerCase();
  var planId = checkout.hasPlan(requested) ? requested : "pro";
  var plan = checkout.plan(planId);
  var sessionUrl = "";

  function el(id) {
    return document.getElementById(id);
  }

  function setText(id, value) {
    var node = el(id);
    if (node) node.textContent = value;
  }

  function renderSummary() {
    setText("checkoutPlan", plan.name);
    setText("checkoutPlanId", plan.id);
    setText("checkoutCredits", String(plan.credits));
    setText("checkoutPrice", plan.price + plan.period);
    var note = el("checkoutNote");
    if (note) note.textContent = "Plan selectat: " + plan.name + ". Checkout-ul nu este configurat — nu se colectează date de card și nu se face nicio plată.";
  }

  function renderAdapter(state) {
    var statusNode = el("checkoutAdapterStatus");
    if (statusNode && checkout.renderStatus) checkout.renderStatus(statusNode);
    var payment = el("checkoutPaymentStatus");
    if (payment) {
      payment.textContent = state.configured
        ? "Configurat"
        : "Neconfigurat — nicio sumă nu se percepe";
    }
  }

  function showNotConfigured(reason) {
    var banner = el("checkoutBanner");
    if (banner) {
      banner.hidden = false;
      var strong = banner.querySelector("strong");
      var span = banner.querySelector("span");
      if (strong) strong.textContent = "Adapter checkout: neconfigurat";
      if (span) {
        span.textContent = reason ||
          "Niciun provider de checkout nu este conectat în această versiune. Nu se percepe nicio sumă, nu se colectează date de card și nu se trimit date de card către un provider.";
      }
    }
    var button = el("startCheckout");
    if (button) {
      button.disabled = true;
      button.textContent = "Start checkout — indisponibil";
      button.title = reason || "Checkout nu este configurat.";
    }
    var note = el("checkoutNote");
    if (note) {
      note.textContent = "Pagina nu atinge bilanțul tău de credite. Nu s-a făcut nicio cerere de plată.";
    }
  }

  function showServerResult(result) {
    var node = el("serverStatus");
    if (!node) return;
    var data = result.data || {};
    var code = data.code || ("HTTP " + result.httpStatus);
    var message = data.message || data.error || "Checkout nu este configurat.";
    node.textContent = "Server: " + code + " — " + message;
  }

  async function boot() {
    renderSummary();
    var state = checkout.status();
    renderAdapter(state);
    var banner = el("checkoutBanner");
    if (banner) banner.hidden = state.configured;

    if (!state.configured) {
      showNotConfigured(state.reason);
      try {
        var result = await checkout.requestSession(planId);
        showServerResult(result);
      } catch (error) {
        var node = el("serverStatus");
        if (node) {
          node.textContent = "Server: unreachable — " + (error && error.message ? error.message : error);
        }
      }
      return;
    }

    try {
      var result = await checkout.requestSession(planId);
      if (result.ready && result.data && result.data.url) {
        sessionUrl = result.data.url;
        var button = el("startCheckout");
        if (button) {
          button.disabled = false;
          button.textContent = "Continua către provider";
        }
        var note = el("checkoutNote");
        if (note) {
          note.textContent = "Sesiunea de plată este creată. Apasă butonul pentru a continua la provider.";
        }
      } else {
        showNotConfigured((result.data && result.data.error) || "Checkout is not ready.");
      }
    } catch (error) {
      showNotConfigured("Could not reach the checkout server: " + (error && error.message ? error.message : error));
    }
  }

  var start = el("startCheckout");
  if (start) {
    start.addEventListener("click", function () {
      if (sessionUrl) window.location.href = sessionUrl;
    });
  }

  boot();
})();