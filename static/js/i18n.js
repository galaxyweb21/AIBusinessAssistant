/* Page language, fully offline. Translations come from /i18n/<code>.js (window.__I18N), shipped with the app.
 * English is the original text: with no language chosen this file only wires the language switcher.
 * Text, placeholders, titles, aria-labels, alt text and button values are translated in place, and again for
 * anything the page adds later (tables, modals, messages). Anything without a translation stays in English.
 * Keep text out of translation with class="notranslate", translate="no" or data-notranslate. */
(function () {
    "use strict";
    var COOKIE = "ui_lang";

    function setLanguage(code) {
        try {
            document.cookie = COOKIE + "=" + encodeURIComponent(code) + "; path=/; max-age=31536000; SameSite=Lax";
        } catch (e) { /* cookies blocked: nothing to remember */ }
        window.location.reload();
    }
    document.addEventListener("click", function (e) {
        var b = e.target.closest && e.target.closest("[data-ui-lang]");
        if (!b) return;
        e.preventDefault();
        setLanguage(b.getAttribute("data-ui-lang"));
    });
    // Receipts and invoices: the picker changes only this document (?lang=), not the screen language.
    document.addEventListener("change", function (e) {
        var d = e.target;
        if (d && d.matches && d.matches("select[data-doc-lang-select]")) {
            var u = new URL(window.location.href);
            u.searchParams.set("lang", d.value);
            window.location.href = u.toString();
        }
    });
    document.addEventListener("change", function (e) {
        var s = e.target;
        if (s && s.matches && s.matches("select[data-ui-lang-select]")) setLanguage(s.value);
    });

    var cfg = window.__I18N;
    if (!cfg || !cfg.map) return;

    var exact = new Map(), patterns = [], memo = new Map();
    var NOTRANS = "script,style,textarea,code,pre,noscript,svg,.notranslate,[translate=no],[data-notranslate]";
    var ATTRS = ["placeholder", "title", "aria-label", "alt", "data-bs-original-title", "data-original-title"];
    var ATTR_SEL = "[placeholder],[title],[aria-label],[alt],[data-bs-original-title],[data-original-title]," +
        "input[type=submit],input[type=button]";

    function norm(s) { return s.replace(/\s+/g, " ").trim(); }
    function escapeRe(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); }

    Object.keys(cfg.map).forEach(function (key) {
        var val = cfg.map[key];
        if (key.indexOf("{") === -1) { exact.set(key, val); return; }
        var order = [], literal = "";
        var src = key.split(/(\{\d+\})/).map(function (part) {
            var m = /^\{(\d+)\}$/.exec(part);
            if (m) { order.push(m[1]); return "(.+?)"; }
            if (part.length > literal.length) literal = part;
            return escapeRe(part);
        }).join("");
        patterns.push({ re: new RegExp("^" + src + "$"), val: val, order: order, literal: literal });
    });
    patterns.sort(function (a, b) { return b.literal.length - a.literal.length; });


    // Dates: month and weekday names inside "29 Dec 2026" or "Mon, 29 Dec" (the server always writes English names).
    var EN_M = "January February March April May June July August September October November December".split(" ");
    var EN_MS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");
    var EN_D = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split(" ");
    var EN_DS = "Mon Tue Wed Thu Fri Sat Sun".split(" ");
    var MONTH_RX = new RegExp("\\b(" + EN_M.concat(EN_MS).sort(function (a, b) { return b.length - a.length; }).join("|") + ")\\b", "g");
    var DAY_RX = new RegExp("\\b(" + EN_D.concat(EN_DS).sort(function (a, b) { return b.length - a.length; }).join("|") + ")\\b", "g");
    var BEFORE_NUM = /\d{1,2}(?:st|nd|rd|th)?\s+$/, AFTER_NUM = /^\s*(?:\d|,\s*\d)/;
    // A bare "May" or "Sun" is a date only next to a number; with loose=true the whole text counts too (chart axes).
    function dateT(text, loose) {
        var names = cfg.dates;
        if (!names || !text) return null;
        var whole = text.trim();
        var out = text.replace(DAY_RX, function (word, w, at) {
            if (!(AFTER_NUM.test(text.slice(at + word.length)) || (loose && word === whole))) return word;
            var i = EN_D.indexOf(word);
            return i > -1 ? names.days[i] : names.days_short[EN_DS.indexOf(word)];
        });
        out = out.replace(MONTH_RX, function (word, w, at, all) {
            var src = all.slice(0, at), rest = all.slice(at + word.length);
            if (!(BEFORE_NUM.test(src) || AFTER_NUM.test(rest) || (loose && word === whole))) return word;
            var i = EN_M.indexOf(word);
            return i > -1 ? names.months[i] : names.months_short[EN_MS.indexOf(word)];
        });
        return out === text ? null : out;
    }
    window.uiDate = function (text) {
        if (typeof text !== "string") return text;
        var t = dateT(text, true);
        return t == null ? text : t;
    };

    function lookup(text) {
        var n = norm(text);
        if (!n || !/[A-Za-z]/.test(n)) return null;
        if (memo.has(n)) return memo.get(n);
        var out = null;
        if (exact.has(n)) {
            out = exact.get(n);
        } else if (n.length < 400) {
            for (var i = 0; i < patterns.length; i++) {
                var p = patterns[i];
                if (p.literal.length > 1 && n.indexOf(p.literal) === -1) continue;
                var m = p.re.exec(n);
                if (!m) continue;
                out = p.val.replace(/\{(\d+)\}/g, function (all, num) {
                    var at = p.order.indexOf(num);
                    if (at === -1) return all;
                    var piece = m[at + 1];
                    return exact.has(piece) ? exact.get(piece) : (dateT(piece, false) || piece);
                });
                break;
            }
        }
        if (out == null) out = dateT(n, false);
        if (memo.size > 5000) memo.clear();
        memo.set(n, out);
        return out;
    }
    window.uiT = function (text) {
        if (typeof text !== "string") return text;
        var t = lookup(text);
        return t == null ? text : text.match(/^\s*/)[0] + t + text.match(/\s*$/)[0];
    };

    function skipped(el) {
        return !!(el && el.closest && el.closest(NOTRANS));
    }
    function textNode(node) {
        var v = node.nodeValue;
        if (!v || !v.trim()) return;
        var t = lookup(v);
        if (t == null || t === norm(v)) return;
        if (skipped(node.parentElement)) return;
        node.nodeValue = v.match(/^\s*/)[0] + t + v.match(/\s*$/)[0];
    }
    function attrs(el) {
        if (skipped(el)) return;
        for (var i = 0; i < ATTRS.length; i++) {
            var v = el.getAttribute(ATTRS[i]);
            if (!v) continue;
            var t = lookup(v);
            if (t != null && t !== v) el.setAttribute(ATTRS[i], t);
        }
        if (el.tagName === "INPUT" && (el.type === "submit" || el.type === "button") && el.value) {
            var tv = lookup(el.value);
            if (tv != null && tv !== el.value) el.value = tv;
        }
    }
    function tree(root) {
        if (!root) return;
        if (root.nodeType === 3) { textNode(root); return; }
        if (root.nodeType !== 1 || skipped(root)) return;
        var w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
        var n, list = [];
        while ((n = w.nextNode())) list.push(n);
        list.forEach(textNode);
        attrs(root);
        root.querySelectorAll(ATTR_SEL).forEach(attrs);
    }

    function start() {
        var t = lookup(document.title);
        if (t) document.title = t;
        tree(document.body);
        new MutationObserver(function (list) {
            list.forEach(function (m) {
                if (m.type === "childList") m.addedNodes.forEach(tree);
                else if (m.type === "characterData") textNode(m.target);
                else if (m.type === "attributes") attrs(m.target);
            });
        }).observe(document.body, {
            childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS
        });
    }
    if (document.body) start(); else document.addEventListener("DOMContentLoaded", start);

    ["alert", "confirm", "prompt"].forEach(function (name) {
        var orig = window[name];
        if (typeof orig !== "function") return;
        window[name] = function (message) {
            var args = Array.prototype.slice.call(arguments);
            if (typeof message === "string") args[0] = window.uiT(message);
            return orig.apply(window, args);
        };
    });
})();
