(() => {
  const LAYOUT_ID = "settings-layout";

  const isSettingsPath = (pathname) => {
    if (pathname.startsWith("/administration/")) return true;
    if (pathname.startsWith("/categories/")) return true;
    if (pathname.startsWith("/exercices/")) return true;
    if (pathname.startsWith("/integrations/")) return true;
    if (pathname === "/securite/" || pathname.startsWith("/securite/")) return true;
    if (pathname.startsWith("/administration/securite/")) return true;
    return false;
  };

  const shouldIntercept = (anchor) => {
    if (!anchor || !anchor.getAttribute("href")) return false;
    if (anchor.dataset.settingsNav === "off") return false;
    if (anchor.hasAttribute("download")) return false;
    if (anchor.target && anchor.target !== "_self") return false;
    if (anchor.getAttribute("href").startsWith("#")) return false;
    let url;
    try {
      url = new URL(anchor.href, window.location.origin);
    } catch {
      return false;
    }
    if (url.origin !== window.location.origin) return false;
    if (url.pathname.includes("/exporter/") || url.pathname.endsWith("/exporter/")) return false;
    return isSettingsPath(url.pathname);
  };

  const syncTitle = (html) => {
    const match = html.match(/<title>([^<]*)<\/title>/i);
    if (match) document.title = match[1].trim();
  };

  const navigateSettings = (url) => {
    if (typeof htmx === "undefined") {
      window.location.href = url;
      return;
    }
    htmx.ajax("GET", url, {
      target: `#${LAYOUT_ID}`,
      select: `#${LAYOUT_ID}`,
      // show:window:top évite le scrollIntoView sur un layout haut (ex. Sécurité → bas de page).
      swap: "outerHTML transition:true show:window:top",
      push: true,
    });
  };

  document.body.addEventListener("click", (event) => {
    if (event.defaultPrevented) return;
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (!document.getElementById(LAYOUT_ID)) return;

    const anchor = event.target.closest("a[href]");
    if (!shouldIntercept(anchor)) return;
    // Liens hors du shell (topbar) : navigation normale.
    if (!anchor.closest(`#${LAYOUT_ID}`)) return;

    event.preventDefault();
    navigateSettings(anchor.href);
  });

  document.body.addEventListener("htmx:beforeSwap", (event) => {
    if (event.detail.target?.id !== LAYOUT_ID) return;
    const html = event.detail.serverResponse || "";
    if (!html.includes(`id="${LAYOUT_ID}"`) && !html.includes(`id='${LAYOUT_ID}'`)) {
      event.detail.shouldSwap = false;
      window.location.href = event.detail.xhr.responseURL || window.location.href;
    }
  });

  document.body.addEventListener("htmx:afterSwap", (event) => {
    const target = event.detail.target;
    const isLayoutSwap =
      target?.id === LAYOUT_ID ||
      (target?.nodeType === 1 && target.querySelector?.(`#${LAYOUT_ID}`));
    if (!isLayoutSwap) return;

    const layout = document.getElementById(LAYOUT_ID);
    if (!layout) return;
    if (event.detail.xhr) syncTitle(event.detail.xhr.response || "");

    window.scrollTo({ top: 0, left: 0, behavior: "auto" });

    const main = layout.querySelector(".settings-main");
    if (main) {
      main.classList.remove("is-entering");
      void main.offsetWidth;
      main.classList.add("is-entering");
    }
    const details = layout.querySelector(".settings-nav-mobile");
    if (details) details.open = false;
  });
})();
