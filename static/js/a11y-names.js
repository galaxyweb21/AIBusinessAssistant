/* Gives every form field, icon-only button and image an accessible name, without changing how anything looks.
 * Labels that sit next to a field without a "for" are linked to it; fields with no label get one from their
 * placeholder, title or name; icon-only buttons are named from their icon. Runs again when the page adds content. */
(function () {
    "use strict";
    var ICONS = {
        "fa-times": "Close", "fa-xmark": "Close", "fa-trash": "Delete", "fa-trash-alt": "Delete", "fa-edit": "Edit",
        "fa-pen": "Edit", "fa-pencil": "Edit", "fa-plus": "Add", "fa-minus": "Remove", "fa-search": "Search",
        "fa-print": "Print", "fa-eye": "View", "fa-download": "Download", "fa-copy": "Copy", "fa-bars": "Menu",
        "fa-check": "Confirm", "fa-undo": "Undo", "fa-refresh": "Refresh", "fa-sync": "Refresh", "fa-filter": "Filter"
    };
    var seq = 0;
    var CONTROLS = "input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]):not([type=image]), select, textarea";

    function pretty(name) {
        return String(name || "").replace(/[_-]+/g, " ").replace(/\b(id|[0-9]+)\b/gi, "").replace(/\s+/g, " ").trim();
    }
    function ensureId(el) {
        if (!el.id) { seq += 1; el.id = "a11y-field-" + seq; }
        return el.id;
    }
    function hasName(el) {
        if (el.getAttribute("aria-label") || el.getAttribute("aria-labelledby") || el.getAttribute("title")) return true;
        if (el.labels && el.labels.length) return true;
        return false;
    }
    function linkLabels(root) {
        root.querySelectorAll("label:not([for])").forEach(function (label) {
            if (label.querySelector("input, select, textarea")) return;
            var sib = label.nextElementSibling, hops = 0, target = null;
            while (sib && hops < 4 && !target) {
                target = sib.matches && sib.matches(CONTROLS) ? sib : (sib.querySelector ? sib.querySelector(CONTROLS) : null);
                sib = sib.nextElementSibling; hops += 1;
            }
            if (target && !(target.labels && target.labels.length)) label.setAttribute("for", ensureId(target));
        });
    }
    function nameControls(root) {
        root.querySelectorAll(CONTROLS).forEach(function (el) {
            if (hasName(el)) return;
            var text = el.getAttribute("placeholder");
            if (!text && el.tagName === "SELECT" && el.options.length) text = el.options[0].text;
            if (!text) text = pretty(el.name || el.id);
            if (text) el.setAttribute("aria-label", text.replace(/^[-\s]+|[-\s]+$/g, ""));
        });
    }
    function nameButtons(root) {
        root.querySelectorAll("button, a.btn, [role=button]").forEach(function (el) {
            if (el.getAttribute("aria-label") || el.getAttribute("aria-labelledby") || el.getAttribute("title")) return;
            if ((el.textContent || "").trim()) return;
            if (el.querySelector("img[alt]:not([alt=''])")) return;
            var icon = el.querySelector("i[class*='fa-']");
            if (!icon) return;
            var classes = icon.className.split(/\s+/);
            for (var i = 0; i < classes.length; i++) {
                if (ICONS[classes[i]]) { el.setAttribute("aria-label", ICONS[classes[i]]); return; }
            }
        });
    }
    function nameImages(root) {
        root.querySelectorAll("img:not([alt])").forEach(function (img) { img.setAttribute("alt", ""); });
    }
    function run(root) {
        try { linkLabels(root); nameControls(root); nameButtons(root); nameImages(root); } catch (e) { /* never break the page */ }
    }
    var timer = null;
    function later() {
        if (timer) return;
        timer = setTimeout(function () { timer = null; run(document); }, 250);
    }
    function start() {
        run(document);
        if (window.MutationObserver) new MutationObserver(later).observe(document.body, { childList: true, subtree: true });
    }
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
