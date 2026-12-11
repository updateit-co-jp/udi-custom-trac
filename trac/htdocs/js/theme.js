/* Apply before the stylesheets load so stored choices don't flash the
 * system theme. This script doesn't depend on jQuery or on the footer. */
(function () {
  "use strict";

  var root = document.documentElement;
  var key = "trac.theme";
  var modes = ["system", "light", "dark"];
  var system = window.matchMedia &&
               window.matchMedia("(prefers-color-scheme: dark)");
  var mode = "system";
  var button;
  var icon;
  var lightIcon;
  var storage;
  var darkSheet = "link[data-trac-dark-stylesheet]";

  function syncSheet(link) {
    var media = mode === "system" ? "screen and (prefers-color-scheme: dark)" :
                mode === "dark" ? "screen" : "not all";
    if (link.media !== media)
      link.media = media;
  }

  // The script runs before the head links are parsed. Also cover styles
  // loaded later by Wiki macros and AJAX previews.
  if (window.MutationObserver) {
    new MutationObserver(function (records) {
      records.forEach(function (record) {
        record.addedNodes.forEach(function (node) {
          if (node.nodeType !== 1)
            return;
          if (node.matches(darkSheet))
            syncSheet(node);
          node.querySelectorAll(darkSheet).forEach(syncSheet);
        });
      });
    }).observe(document.head, {childList: true});
  }

  function normalize(value) {
    return modes.indexOf(value) === -1 ? "system" : value;
  }

  function applyTheme() {
    document.querySelectorAll(darkSheet).forEach(syncSheet);
    var theme = mode === "system" ?
                (system && system.matches ? "dark" : "light") : mode;
    if (icon) {
      var iconUrl = theme === "dark" ?
                    icon.getAttribute("data-trac-dark-icon") : lightIcon;
      if (icon.getAttribute("href") !== iconUrl)
        icon.setAttribute("href", iconUrl);
    }
    document.querySelectorAll("img[data-trac-dark-src]").forEach(function (img) {
      if (!img.hasAttribute("data-trac-light-src"))
        img.setAttribute("data-trac-light-src", img.getAttribute("src"));
      var src = theme === "dark" ? img.getAttribute("data-trac-dark-src") :
                                   img.getAttribute("data-trac-light-src");
      if (img.getAttribute("src") !== src)
        img.setAttribute("src", src);
    });
    if (button) {
      button.querySelectorAll("[data-mode]").forEach(function (label) {
        label.hidden = label.getAttribute("data-mode") !== mode;
      });
    }
    if (root.getAttribute("data-trac-theme") !== theme) {
      root.setAttribute("data-trac-theme", theme);
      document.dispatchEvent(new Event("trac:themechange"));
    }
  }

  try {
    storage = window.localStorage;
    mode = normalize(storage.getItem(key));
  } catch (e) {
    // Storage may be disabled; the button still works on the current page.
  }
  applyTheme();

  if (system && system.addEventListener)
    system.addEventListener("change", applyTheme);
  else if (system && system.addListener)
    system.addListener(applyTheme);

  window.addEventListener("storage", function (event) {
    if (event.key === key || event.key === null) {
      // Ignore sessionStorage notifications (which can come from an iframe).
      if (event.storageArea !== storage)
        return;
      mode = normalize(event.newValue);
      applyTheme();
    }
  });

  document.addEventListener("DOMContentLoaded", function () {
    button = document.querySelector("[data-trac-theme-toggle]");
    icon = document.querySelector("link[data-trac-dark-icon]");
    if (icon)
      lightIcon = icon.getAttribute("href");
    applyTheme();
    if (!button)
      return;
    button.hidden = false;
    button.addEventListener("click", function () {
      mode = modes[(modes.indexOf(mode) + 1) % modes.length];
      try {
        if (mode === "system")
          storage.removeItem(key);
        else
          storage.setItem(key, mode);
      } catch (e) {
        // Keep the choice in memory when persistence isn't available.
      }
      applyTheme();
    });
  });
})();
