(function () {
  "use strict";

  // Checkout adapter seam.
  //
  // A provider may only be marked configured when it is actually configured
  // AND a provider adapter is registered below. This build ships with no
  // provider, so every checkout request returns a clear not-configured state.
  // Public identifiers only: never put a secret key in this file. Secrets
  // belong server-side, behind a request that creates a provider session.
  var CONFIG = {
    provider: null,
    priceIds: {
      starter: null,
      pro: null,
      business: null
    }
  };

  // Add a provider adapter only when that provider is real and configured.
  // Each adapter must expose start(plan) and must never receive card data.
  var PROVIDERS = {};

  var PLANS = {
    starter: {
      id: "starter",
      name: "Starter",
      credits: 50,
      price: "$9",
      period: "/ lună"
    },
    pro: {
      id: "pro",
      name: "Pro",
      credits: 500,
      price: "$29",
      period: "/ lună",
      featured: true
    },
    business: {
      id: "business",
      name: "Business",
      credits: 2000,
      price: "$99",
      period: "/ lună"
    }
  };

  function hasPlan(planId) {
    return Object.prototype.hasOwnProperty.call(PLANS, planId);
  }

  function plan(planId) {
    return PLANS[planId] || PLANS.pro;
  }

  function status() {
    var ids = ["starter", "pro", "business"];
    var hasPrices = ids.every(function (id) {
      return !!CONFIG.priceIds[id];
    });
    var hasProvider = !!CONFIG.provider && Object.prototype.hasOwnProperty.call(PROVIDERS, CONFIG.provider);
    var configured = hasProvider && hasPrices;
    return {
      configured: configured,
      provider: configured ? CONFIG.provider : null,
      mode: configured ? "configured" : "not_configured",
      reason: configured
        ? ""
        : "Niciun provider de checkout nu este configurat în această versiune."
    };
  }

  // Returns a plain preparation object. No amount or currency is invented:
  // the displayed price is app content, and a real provider session would
  // supply the authoritative amount server-side.
  function prepare(planId) {
    var selected = plan(planId);
    var state = status();
    if (!state.configured) {
      return {
        ready: false,
        plan: selected,
        reason: state.reason
      };
    }
    return {
      ready: true,
      plan: selected,
      reason: ""
    };
  }

  // Ask the server for a provider session. The server is the gate: this build
  // returns 501 checkout_not_configured. A later implementation can return a
  // real session object here without changing the page.
  async function requestSession(planId) {
    var response = await fetch("/api/checkout/session", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ plan: planId })
    });
    var data = null;
    try {
      data = await response.json();
    } catch (error) {
      data = null;
    }
    return {
      httpStatus: response.status,
      data: data,
      ready: !!data && data.ready === true
    };
  }

  // Kept as the explicit provider entry point. It must not be used until a
  // provider adapter is registered and the server has a session.
  function start(planId) {
    var prepared = prepare(planId);
    if (!prepared.ready) throw new Error(prepared.reason);
    if (!Object.prototype.hasOwnProperty.call(PROVIDERS, CONFIG.provider)) {
      throw new Error("No provider adapter is registered.");
    }
    throw new Error("The provider adapter is not implemented in this build.");
  }

  function renderStatus(container) {
    if (!container) return;
    var state = status();
    container.classList.toggle("is-configured", state.configured);
    container.replaceChildren();
    var dot = document.createElement("span");
    dot.className = "checkout-dot";
    dot.setAttribute("aria-hidden", "true");
    var copy = document.createElement("div");
    var strong = document.createElement("strong");
    strong.textContent = state.configured
      ? "Adapter checkout: configurat"
      : "Adapter checkout: neconfigurat";
    var detail = document.createElement("span");
    detail.textContent = state.configured
      ? "Provider: " + state.provider + "."
      : "Niciun provider de checkout nu este conectat în această versiune. Alegerea unui plan nu percepe nicio sumă și nu se colectează date de card.";
    copy.appendChild(strong);
    copy.appendChild(detail);
    container.appendChild(dot);
    container.appendChild(copy);
  }

  window.ViralioCheckout = {
    status: status,
    plan: plan,
    hasPlan: hasPlan,
    prepare: prepare,
    requestSession: requestSession,
    start: start,
    renderStatus: renderStatus
  };
})();