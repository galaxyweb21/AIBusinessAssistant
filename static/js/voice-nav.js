/*
 * Voice navigation for the Business Assistant.
 *
 * - Opt-in: nothing listens until the user clicks the mic (or Alt+Shift+V).
 * - Uses the browser's SpeechRecognition (Chrome/Edge/Safari). Hidden if unsupported.
 * - Navigation targets come from the server (already filtered by the user's role).
 * - Deliberately NO destructive commands (delete, refund). Completing a sale, submitting a form and logging out always ask to confirm.
 */
(function (root, factory) {
    var api = factory();
    if (typeof module === 'object' && module.exports) { module.exports = api; }
    else { root.VoiceNavCore = api; }
    if (typeof document !== 'undefined') {
        if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function () { api.boot(); }, { once: true });
        else api.boot();
    }
})(typeof window !== 'undefined' ? window : this, function () {
    'use strict';

    // ---------- pure helpers (unit-tested under node) ----------
    var LEAD = /^(?:(?:please|hey|ok|okay)\s+)*(?:(?:can|could|would)\s+you\s+)?(?:(?:please)\s+)?(?:go\s+to|goto|go|open|show\s+me|show|take\s+me\s+to|take\s+me|navigate\s+to|switch\s+to|visit|view|bring\s+up|display)?\s*(?:the\s+|my\s+|a\s+)?/;
    var TRAIL = /\s+(?:page|screen|please|now|section|tab)$/;

    function normalize(text) {
        return String(text || '').toLowerCase().replace(/(\d)\.(\d)/g, '$1~$2').replace(/[^a-z0-9~\s]/g, ' ').replace(/~/g, '.').replace(/\s+/g, ' ').trim();  // keeps decimal points in numbers
    }

    function stripFiller(text) {
        var t = normalize(text);
        var prev;
        do { prev = t; t = t.replace(LEAD, '').replace(TRAIL, '').trim(); } while (t !== prev);
        return t;
    }

    function levenshtein(a, b) {
        if (a === b) return 0;
        var m = a.length, n = b.length;
        if (!m) return n; if (!n) return m;
        var prev = new Array(n + 1), cur = new Array(n + 1), i, j;
        for (j = 0; j <= n; j++) prev[j] = j;
        for (i = 1; i <= m; i++) {
            cur[0] = i;
            for (j = 1; j <= n; j++) {
                cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a.charCodeAt(i - 1) === b.charCodeAt(j - 1) ? 0 : 1));
            }
            var tmp = prev; prev = cur; cur = tmp;
        }
        return prev[n];
    }

    function similarity(a, b) {
        if (!a || !b) return 0;
        if (a === b) return 1;
        var longest = Math.max(a.length, b.length);
        return 1 - levenshtein(a, b) / longest;
    }

    // ---------- pronunciation tolerance ----------
    // Speech engines mis-hear accented speech in predictable ways ("sope" for soap, "sail" for sale,
    // "tree" for three). Three layers: (1) a phonetic key so words that SOUND alike match, (2) a table of
    // common mis-hearings of our command vocabulary, (3) the engine's alternative transcripts.

    /** Rough phonetic key of one word: sound-alike spellings collapse to the same key. */
    function phoneticWord(word) {
        var w = String(word || '').toLowerCase().replace(/[^a-z]/g, '');
        if (w.length < 2) return w;
        w = w.replace(/^(?:kn|gn|pn)/, 'n').replace(/^wr/, 'r').replace(/^wh/, 'w').replace(/^x/, 's')
            .replace(/mb$/, 'm').replace(/ph/g, 'f').replace(/gh(?=t)/g, '').replace(/ough/g, 'o')
            .replace(/tch/g, 'ch').replace(/dg/g, 'j').replace(/ck/g, 'k').replace(/q/g, 'k').replace(/x/g, 'ks')
            .replace(/sch/g, 'sk').replace(/th/g, 't').replace(/sh|ch/g, 'x')
            .replace(/c(?=[eiy])/g, 's').replace(/c/g, 'k').replace(/z/g, 's').replace(/v/g, 'f')
            .replace(/(?:er|or|ar|ur)(s?)$/, 'a$1');   // non-rhotic endings: customer ~ customa
        if (w.length > 3 && /[^s]s$/.test(w)) w = w.slice(0, -1);     // plural: customers ~ customa
        var first = w.charAt(0);
        if (/[aeiou]/.test(first)) first = 'a';
        w = first + w.slice(1).replace(/[aeiouyhw]/g, '');
        return w.replace(/(.)\1+/g, '$1');
    }

    function phoneticKey(text) {
        return normalize(text).split(' ').map(phoneticWord).join('');
    }

    /** Text similarity, or sound-alike similarity if that is higher (0..1). */
    function fuzzy(a, b) {
        var best = similarity(a, b);
        if (best >= 0.93) return best;
        var ka = phoneticKey(a), kb = phoneticKey(b);
        if (ka.length >= 3 && kb.length >= 3) {
            var ps = ka === kb ? 0.93 : 0.93 * similarity(ka, kb);
            if (ps > best) best = ps;
        }
        return best;
    }

    /** Common mis-hearings of the words this app listens for. Applied only as a second attempt. */
    var MISHEARD = [
        [/\b(?:sail|sails|sael)\b/g, function (m) { return /s$/.test(m) ? 'sales' : 'sale'; }],
        [/^(?:cell|sale|sail)\s+(?=\S)/, 'sell '],
        [/^(?:ad|ed|had|odd|at)\s+(?=\S)/, 'add '],
        [/\b(?:cache|cashe|cash in|cass)\b/g, 'cash'],
        [/\b(?:mo mo|moh moh|mommo|mo mu|mummo)\b/g, 'momo'],
        [/\bmobile (?:mummy|mani|monday|mobile|many|honey|mommy)\b/g, 'mobile money'],
        [/\b(?:with|by|using) (?:car|cart|cards|guard)\b/g, function (m) { return m.split(' ')[0] + ' card'; }],
        [/\b(?:conform|confirmed|confirmation|confirm it|confirm that)\b/g, 'confirm'],
        [/\b(?:cancelled|canceled|cancel it|cancel that|council)\b/g, 'cancel'],
        [/\bcheck(?:ed)? out\b/g, 'checkout'],
        [/\b(?:dash board|dashed board)\b/g, 'dashboard'],
        [/\b(?:in ventory|inventor y|inventry|inventories)\b/g, 'inventory'],
        [/\b(?:customer s|custom as|customas|custom us)\b/g, 'customers'],
        [/\b(?:suppliers s|supply us|suppliers'?)\b/g, 'suppliers'],
        [/\b(?:purchasers|purchased)\b/g, 'purchases'],
        [/\b(?:this count|the discount)\b/g, 'discount'],
        [/\b(?:tacks|tax's|texts?)\b/g, 'tax'],
        [/^(?:scam|skin|scan a)\s+(?=bar|code|\d)/, 'scan '],
        [/\blow (?:stalk|stuck|sock|stoke)\b/g, 'low stock'],
        [/\bout of (?:stalk|stuck|sock|stoke)\b/g, 'out of stock'],
        [/\b(?:re fresh|reefresh)\b/g, 'refresh'],
        [/\b(?:scrawl|scrawled)\b/g, 'scroll'],
        [/\bpro[ -]?(?:former|forma|foma|fomer)\b/g, 'pro forma'],
        [/\bexactly\b/g, 'exact'],
        [/\bthe total (?:is|as)\b/g, 'total'],
        [/\bstop (?:listen|listening to me)\b/g, 'stop listening']
    ];

    // Number words as commonly heard from West African and other accents. Only used right after a
    // quantity/amount verb so product names ("free range eggs") are not rewritten.
    var NUMBER_HEARD = { tree: 'three', tirty: 'thirty', tirteen: 'thirteen', tertin: 'thirteen', fourty: 'forty', fife: 'five', fiv: 'five',
        sebben: 'seven', sevin: 'seven', wan: 'one', won: 'one', tu: 'two', tou: 'two', sicks: 'six', sics: 'six', nain: 'nine',
        tenn: 'ten', ate: 'eight', hundret: 'hundred', hunded: 'hundred', tousand: 'thousand', fifti: 'fifty', sixti: 'sixty', fourti: 'forty' };
    var QTY_VERB = /^(?:add|sell|put|remove|amount|paid|pay|tax|discount|set|ring up|page)\b/;

    /** Text for the speech synthesiser: no symbols or emoji, numbers/units read naturally. */
    function speakable(text, max) {
        var t = String(text || '')
            .replace(/\u00d7/g, ' times ').replace(/[\u2026]+/g, ' ')
            .replace(/[\u201c\u201d"`*_#<>\[\]{}|~^]/g, ' ')
            .replace(/[\u2190-\u21FF\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]|[\uD83C-\uD83E][\uDC00-\uDFFF]/g, ' ')
            .replace(/\bGH[\u20b5\u00a2S]?\s?(?=\d)/gi, 'cedis ').replace(/[\u20b5\u00a2]\s?(?=\d)/g, 'cedis ')
            .replace(/\s*\(([^)]*)\)/g, ', $1')
            .replace(/\s+/g, ' ').trim();
        max = max || 240;
        return t.length > max ? t.slice(0, max) : t;
    }

    /** Second-chance rewriting of likely mis-hearings. Returns normalized text (possibly unchanged). */
    function repairSpeech(text) {
        var t = normalize(text);
        MISHEARD.forEach(function (r) { t = t.replace(r[0], r[1]); });
        if (QTY_VERB.test(t)) {
            t = t.split(' ').map(function (w, i) { return i > 0 && NUMBER_HEARD[w] ? NUMBER_HEARD[w] : w; }).join(' ');
        }
        return t.replace(/\s+/g, ' ').trim();
    }

    /** Everything worth trying for one utterance: each alternative transcript, then its repaired form. */
    function candidates(alternatives) {
        var list = [], seen = {};
        [].concat(alternatives || []).forEach(function (alt) {
            [normalize(alt), repairSpeech(alt)].forEach(function (c) {
                if (c && !seen[c]) { seen[c] = 1; list.push(c); }
            });
        });
        return list;
    }


    /**
     * commands: [{label, url, phrases: [..]}]. Returns
     * {status:'match', command} | {status:'ambiguous', options:[..]} | {status:'none'}
     */
    function matchNavigation(heard, commands) {
        var target = stripFiller(heard);
        if (!target) return { status: 'none' };
        var scored = [];
        commands.forEach(function (cmd) {
            var best = 0;
            cmd.phrases.forEach(function (p) {
                var np = normalize(p);
                var s = fuzzy(target, np);
                // spoken text containing the whole phrase ("sales history please") still counts
                if (s < 1 && np.length >= 4 && (' ' + target + ' ').indexOf(' ' + np + ' ') !== -1) s = Math.max(s, 0.9);
                if (s > best) best = s;
            });
            if (best >= 0.8) scored.push({ cmd: cmd, score: best });
        });
        if (!scored.length) return { status: 'none' };
        scored.sort(function (a, b) { return b.score - a.score; });
        if (scored.length > 1 && scored[0].score - scored[1].score < 0.05 && scored[0].score < 1) {
            return { status: 'ambiguous', options: scored.slice(0, 3).map(function (s) { return s.cmd.label; }) };
        }
        return { status: 'match', command: scored[0].cmd };
    }

    /** Best guess for a phrase that matched nothing well enough: {command, score} or null. */
    function closestNavigation(heard, commands) {
        var target = stripFiller(heard);
        if (!target || target.length < 3) return null;
        var best = null;
        commands.forEach(function (cmd) {
            cmd.phrases.forEach(function (p) {
                var np = normalize(p), s = fuzzy(target, np);
                if (!best || s > best.score) best = { command: cmd, score: s };
            });
        });
        return best && best.score >= 0.55 && best.score < 0.8 ? best : null;
    }

    /** Page/utility commands. Returns {action, arg?} or null. */
    function parseUtility(heard) {
        var t = normalize(heard);
        if (!t) return null;
        var m;
        if (/^(?:go\s+)?back$/.test(t)) return { action: 'back' };
        if (/^(?:go\s+)?forward$/.test(t)) return { action: 'forward' };
        if (/^(?:reload|refresh)(?: the)?(?: page)?$/.test(t)) return { action: 'reload' };
        if (/^scroll (?:to the )?(?:top|up to top)$|^(?:go )?to (?:the )?top$/.test(t)) return { action: 'scroll', arg: 'top' };
        if (/^scroll (?:to the )?(?:bottom)$|^(?:go )?to (?:the )?bottom$/.test(t)) return { action: 'scroll', arg: 'bottom' };
        if (/^scroll up$|^page up$/.test(t)) return { action: 'scroll', arg: 'up' };
        if (/^scroll down$|^page down$/.test(t)) return { action: 'scroll', arg: 'down' };
        if (/^(?:stop|pause|turn off|disable)(?: listening| voice| voice control)?$|^(?:stop|exit) voice(?: control)?$/.test(t)) return { action: 'stop' };
        if (/^(?:help|what can i say|voice help|show commands|list commands)$/.test(t)) return { action: 'help' };
        if (/^(?:turn on |switch on |enable )?(?:voice replies|spoken replies|speak(?:ing)? replies|talk back|speak to me)(?: on)?$|^(?:read (?:replies|everything) (?:out|aloud)|speak up)$/.test(t)) return { action: 'speak', arg: 'on' };
        if (/^(?:mute|be quiet|stop talking|silence|quiet)$|^(?:turn off |switch off |disable )?(?:voice replies|spoken replies|speak(?:ing)? replies|talk back)(?: off)?$|^(?:voice replies|spoken replies|talk back) off$/.test(t) && !/^(?:turn on|enable)/.test(t)) return { action: 'speak', arg: 'off' };
        if (/^(?:repeat(?: that)?|say (?:that|it) again|read (?:that|it) (?:out|again|aloud)|what did you say)$/.test(t)) return { action: 'repeat' };
        if (/^(?:log ?out|sign ?out|log me out|sign me out|log off|end session)$/.test(t)) return { action: 'logout' };
        if (/^(?:what(?: is|s) (?:this|the) page|what page is this|describe(?: this| the)?(?: page| screen)?|about this page|page description|explain (?:this )?page|where am i|what can i do here|what is this)$/.test(t)) return { action: 'describe' };
        if (/^read(?: out)?(?: this| the)?(?: whole| entire| current)? (?:page|screen)(?: out| aloud| to me)?$|^read (?:it|everything|the page) (?:out|aloud)$/.test(t)) return { action: 'readpage', arg: 'all' };
        if (/^(?:stop reading|stop speaking|hush|enough|that is enough|thats enough|skip)$/.test(t)) return { action: 'hush' };
        if (/^(?:type|keyboard|typed|text) (?:a )?(?:command|commands)?(?: box| bar)?$|^(?:open|show) (?:the )?(?:command|type|typing) (?:box|bar)$/.test(t)) return { action: 'typebox' };
        if (/^(?:use |switch to |go )?(?:offline|on device|on-device|local) (?:speech|voice|mode|recognition)$|^work offline$|^use (?:the )?(?:microphone|speech) offline$/.test(t)) return { action: 'speechmode', arg: 'local' };
        if (/^(?:use |switch to |go )?(?:online|cloud) (?:speech|voice|mode|recognition)$|^work online$/.test(t)) return { action: 'speechmode', arg: 'online' };
        if (/^(?:speech|voice) mode(?: status)?$|^am i offline$/.test(t)) return { action: 'speechmode', arg: 'status' };
        if (/^print(?: this| this page| it)?$/.test(t)) return { action: 'print' };
        if (/^(?:open|show|view|see|display|close|hide|dismiss) (?:the |my )?(?:cart|basket|current order|trolley)$/.test(t)) return { action: 'cartview', arg: /^(?:close|hide|dismiss)/.test(t) ? 'close' : 'open' };
        if (/^(?:open |start |go to )?(?:checkout|check out|pay)$/.test(t)) return { action: 'checkout' };
        if ((m = t.match(/^(?:search|find)(?: in)? (?:the )?(?:menu|sidebar|navigation)(?: for)?\s+(.+)$/))) return { action: 'menusearch', arg: m[1] };
        if ((m = t.match(/^(?:search|find|look)(?: (?:the )?(?:list|table|page|customers|products|sales|suppliers|staff|orders|inventory|purchases|taxes|discounts))? (?:for|up)\s+(.+)$|^(?:search|find|lookup|look up)\s+(.+)$/))) return { action: 'search', arg: m[1] || m[2] };
        if (/^clear (?:the )?search$/.test(t)) return { action: 'search', arg: '' };
        return null;
    }


    // ---------- till (POS) parsing ----------
    var NUMBER_WORDS = { a: 1, an: 1, one: 1, two: 2, to: 2, too: 2, three: 3, four: 4, for: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10,
        eleven: 11, twelve: 12, thirteen: 13, fourteen: 14, fifteen: 15, sixteen: 16, seventeen: 17, eighteen: 18, nineteen: 19, twenty: 20 };
    var MAX_QTY = 50;
    var PAYMENT_WORDS = { cash: 'Cash', 'mobile money': 'Mobile Money', momo: 'Mobile Money', card: 'Card', 'bank transfer': 'Bank Transfer', bank: 'Bank Transfer' };

    function toNumber(word) {
        if (/^\d+$/.test(word)) return parseInt(word, 10);
        return Object.prototype.hasOwnProperty.call(NUMBER_WORDS, word) ? NUMBER_WORDS[word] : null;
    }

    /** Till commands. Returns {action, ...} or null. Nothing here is executed without a confirmation step when it spends/clears. */
    function parseTill(heard) {
        var t = normalize(heard), m;
        if (!t) return null;
        if (/^(?:confirm|yes|yep|yeah|go ahead|do it|proceed)$/.test(t)) return { action: 'confirm' };
        if (/^(?:cancel|no|nope|never mind|nevermind|abort|stop that)$/.test(t)) return { action: 'cancel' };
        if (/^(?:what is the total|whats the total|what s the total|read the total|read total|how much|how much is it|total|the total)$/.test(t)) return { action: 'total' };
        if (/^(?:undo|undo that|undo the last(?: one)?|undo remove|put it back|bring it back|restore (?:it|that|the item))$/.test(t)) return { action: 'undo' };
        if (/^(?:clear|empty|reset) (?:the |my )?(?:cart|basket|order)$/.test(t)) return { action: 'clear' };
        if (/^(?:complete|finish|finalize|finalise|process)(?: the| this)? (?:sale|order|transaction)$/.test(t)) return { action: 'complete' };
        if (/^(?:make |create |generate )?(?:a )?pro ?forma(?: invoice)?$/.test(t)) return { action: 'proforma' };
        if ((m = t.match(/^(?:pay|payment|paid|set payment)(?: with| by| using| to| is)? (cash|mobile money|momo|card|bank transfer|bank)$/))) return { action: 'pay', method: PAYMENT_WORDS[m[1]] };
        if (/^(?:apply |set |use |select )?no tax$/.test(t)) return { action: 'tax', name: 'no tax' };
        if ((m = t.match(/^(?:apply |set |use |select )?tax (.+)$/))) return { action: 'tax', name: m[1] };
        if (/^(?:apply |set |use |select )?no discount$|^(?:apply |set |use |select )?discount none$/.test(t)) return { action: 'discount', name: 'none' };
        if ((m = t.match(/^(?:apply |set |use |select )?discount (.+)$/))) return { action: 'discount', name: m[1] };
        if (/^(?:exact|exact amount|exact cash|exact change|paid exactly)$/.test(t)) return { action: 'exact' };
        if ((m = t.match(/^(?:amount paid|amount received|customer paid|received|paid|set amount(?: paid)?(?: to)?)\s+(.+)$/))) {
            var amt = parseAmount(m[1]); if (amt !== null) return { action: 'amount', amount: amt };
        }
        if (/^(?:select|pick|choose|add|new|open) (?:a |the )?customer$|^customer$/.test(t)) return { action: 'customer' };
        if ((m = t.match(/^scan(?: barcode| code)? ([0-9 ]+)$/))) return { action: 'scan', code: m[1].replace(/ /g, '') };
        if ((m = t.match(/^(?:remove|take out|take off)\s+(.+?)(?:\s+from (?:the )?(?:cart|basket|order))?$/))) {
            return { action: 'remove', name: m[1] };
        }
        // change a line already in the cart: "make it five", "change water to 3", "set quantity of water to ten"
        if ((m = t.match(/^(?:make|set|change|update) (?:it|that|the last one)(?: to)? (\S+)$/)) && toNumber(m[1]) !== null) return { action: 'setqty', name: '', qty: toNumber(m[1]) };
        if ((m = t.match(/^(?:make|set|change|update) (?:the )?(?:(?:quantity|qty|amount) (?:of |for )?)?(.+?) (?:to |at )?(\S+)$/)) && toNumber(m[2]) !== null && !/^(?:it|that|payment|tax|discount|amount paid)\b/.test(m[1]))
            return { action: 'setqty', name: m[1], qty: toNumber(m[2]) };
        var ADD_VERB = '(?:add|sell|put|ring up|give me|get me|i want|i need|i will take|i ll take|ill take|can i have|let me have|another|one more)';
        if ((m = t.match(new RegExp('^' + ADD_VERB + '\\s+(.+?)(?:\\s+(?:to|in|into) (?:the |my )?(?:cart|basket|order))?$'))) && !/^(?:to|in|into)\s/.test(m[1])) {
            var segs = m[1].split(/\s+(?:and|then|plus|and then)\s+/);
            // "two gloves and three tv": several items in one go, only when every part starts with a quantity
            if (segs.length > 1 && segs.every(function (sg) { var w = sg.split(' '); return w.length > 1 && toNumber(w[0]) !== null; })) {
                return { action: 'addmany', items: segs.map(function (sg) { return itemWithQty(sg); }) };
            }
            var one = itemWithQty(m[1]);
            if (/^(?:another|one more)\b/.test(t) && !/^(?:another|one more)\s+(?:and|then)/.test(t)) one.qty = 1;
            return { action: 'add', name: one.name, qty: one.qty };
        }
        return null;
    }

    /** "two of the gloves", "3 gloves", "gloves times three", "more gloves" -> {name, qty} */
    function itemWithQty(text) {
        var rest = text, qty = 1, tm;
        if ((tm = rest.match(/^(.+?)\s+(?:x|times)\s+(\S+)$/)) && toNumber(tm[2]) !== null) { rest = tm[1]; qty = toNumber(tm[2]); }
        else {
            var parts = rest.split(' '), n = toNumber(parts[0]);
            if (n !== null && parts.length > 1) { qty = n; rest = parts.slice(1).join(' ').replace(/^(?:x|of|more)\s+/, ''); }
        }
        rest = rest.replace(/^(?:more|another)\s+/, '');
        return { name: rest, qty: Math.min(Math.max(qty, 1), MAX_QTY) };
    }

    /**
     * items: [{id, name, aliases?: [..]}] -> {status:'match', item} | {status:'ambiguous', options} | {status:'none'}
     * A nickname ("aliases") counts exactly like the product's own name.
     */
    function matchProduct(heard, items) {
        var target = normalize(heard).replace(/^(?:the|a|an)\s+/, '');
        var rawTarget = normalize(heard);
        if (!target) return { status: 'none' };
        var tTokens = target.split(' ');
        function names(it) { return [normalize(it.name)].concat((it.aliases || []).map(normalize)).filter(Boolean); }
        function label(it) { return it.name; }
        function unique(list) { var seen = {}; return list.filter(function (x) { return seen[label(x)] ? false : (seen[label(x)] = true); }); }
        var exact = items.filter(function (it) { var n = names(it); return n.indexOf(target) !== -1 || n.indexOf(rawTarget) !== -1; });
        if (exact.length === 1) return { status: 'match', item: exact[0] };
        var contain = items.filter(function (it) {
            return names(it).some(function (nm) {
                var nt = nm.split(' ');
                return tTokens.every(function (tk) { return nt.some(function (n) { return n === tk || (tk.length >= 3 && n.indexOf(tk) === 0) || (tk.length >= 3 && n.length >= 3 && phoneticWord(tk) === phoneticWord(n)); }); });
            });
        });
        if (contain.length === 1) return { status: 'match', item: contain[0] };
        if (contain.length > 1) return { status: 'ambiguous', options: unique(contain).slice(0, 4).map(label) };
        var scored = items.map(function (it) {
            var best = 0;
            names(it).forEach(function (nm) { var s = fuzzy(target, nm); if (s > best) best = s; });
            return { it: it, s: best };
        }).filter(function (x) { return x.s >= 0.8; }).sort(function (a, b) { return b.s - a.s; });
        if (scored.length === 1 || (scored.length > 1 && scored[0].s - scored[1].s >= 0.08)) return { status: 'match', item: scored[0].it };
        if (scored.length > 1) return { status: 'ambiguous', options: unique(scored.map(function (x) { return x.it; })).slice(0, 4).map(label) };
        return { status: 'none' };
    }


    var UNITS = { zero: 0, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10, eleven: 11, twelve: 12, thirteen: 13, fourteen: 14, fifteen: 15, sixteen: 16, seventeen: 17, eighteen: 18, nineteen: 19 };
    var TENS = { twenty: 20, thirty: 30, forty: 40, fifty: 50, sixty: 60, seventy: 70, eighty: 80, ninety: 90 };

    /** "50", "12.5", "fifty", "one hundred and twenty" -> number, else null (supports up to 9999). */
    function parseAmount(text) {
        var t = normalize(text).replace(/\b(?:ghana )?(?:cedis?|ghc|gh)\b/g, '').replace(/\s+/g, ' ').trim();
        if (!t) return null;
        if (/^\d+(?: ?\d{3})*(?:\.\d{1,2})?$/.test(t.replace(/(\d) (\d)/g, '$1$2'))) return parseFloat(t.replace(/ /g, ''));
        var total = 0, current = 0, seen = false, words = t.split(' ');
        for (var i = 0; i < words.length; i++) {
            var w = words[i];
            if (w === 'and') continue;
            if (Object.prototype.hasOwnProperty.call(UNITS, w)) { current += UNITS[w]; seen = true; }
            else if (Object.prototype.hasOwnProperty.call(TENS, w)) { current += TENS[w]; seen = true; }
            else if (w === 'hundred') { current = (current || 1) * 100; seen = true; }
            else if (w === 'thousand') { total += (current || 1) * 1000; current = 0; seen = true; }
            else return null;
        }
        return seen ? total + current : null;
    }

    /** Page-level (non-till) controls. Returns {action, arg} or null. Complements parseUtility. */
    function parsePageControl(heard) {
        var t = normalize(heard), m;
        if (!t) return null;
        if (/^(?:next|next page|go to next page|go to the next page)$/.test(t)) return { action: 'page', arg: 'next' };
        if (/^(?:previous|previous page|prev page|go to previous page|go to the previous page)$/.test(t)) return { action: 'page', arg: 'prev' };
        if ((m = t.match(/^(?:go to )?page (\d+|[a-z]+)$/))) { var n = toNumber(m[1]); if (n) return { action: 'page', arg: String(n) }; }
        if (/^(?:export|export to csv|export csv|download csv)$/.test(t)) return { action: 'export', arg: 'csv' };
        if (/^(?:export pdf|export to pdf|download pdf)$/.test(t)) return { action: 'export', arg: 'pdf' };
        if (/^(?:dark mode|night mode|switch to dark mode|turn on dark mode|enable dark mode)$/.test(t)) return { action: 'theme', arg: 'dark' };
        if (/^(?:light mode|day mode|switch to light mode|turn off dark mode|disable dark mode)$/.test(t)) return { action: 'theme', arg: 'light' };
        if (/^(?:toggle|switch|change) (?:the )?(?:theme|mode|dark mode)$/.test(t)) return { action: 'theme', arg: 'toggle' };
        if (/^(?:toggle|collapse|expand|hide|show) (?:the )?(?:menu|sidebar|side bar)$/.test(t)) return { action: 'menu' };
        if (/^(?:full ?screen|enter full ?screen|exit full ?screen|toggle full ?screen)$/.test(t)) return { action: 'fullscreen' };
        if (/^(?:show |view |open )?(?:low stock|products running low|running low)$/.test(t)) return { action: 'stock', arg: 'low' };
        if (/^(?:show |view |open )?(?:out of stock|sold out products)$/.test(t)) return { action: 'stock', arg: 'out' };
        if ((m = t.match(/^(?:ask|tell) (?:the )?(?:ai|assistant|ai assistant|business assistant) (?:about |to |that )?(.+)$/))) return { action: 'ask', arg: m[1] };
        return null;
    }


    // ---------- forms, filters, clicks, reading (pure parsers + value cleaning) ----------
    var DIGIT_WORDS = { zero: 0, oh: 0, nil: 0, one: 1, two: 2, to: 2, too: 2, three: 3, tree: 3, four: 4, for: 4, fore: 4, five: 5, fife: 5, six: 6, seven: 7, eight: 8, ate: 8, nine: 9, niner: 9 };
    var TEEN_WORDS = { ten: 10, eleven: 11, twelve: 12, thirteen: 13, fourteen: 14, fifteen: 15, sixteen: 16, seventeen: 17, eighteen: 18, nineteen: 19 };
    var TENS_WORDS = { twenty: 20, thirty: 30, forty: 40, fourty: 40, fifty: 50, sixty: 60, seventy: 70, eighty: 80, ninety: 90 };

    /** "two hundred and fifty point five" -> "250.5"; digits pass through; null when it is not a number. */
    function spokenNumber(text) {
        var tokens = normalize(text).split(' ').filter(Boolean), total = 0, cur = 0, seen = false, i, w, frac = null;
        for (i = 0; i < tokens.length; i++) {
            w = tokens[i];
            if (w === 'and' || w === 'a' && tokens[i + 1] === 'hundred') { if (w === 'a') { cur = 1; seen = true; } continue; }
            if (w === 'point' || w === 'dot') { frac = ''; continue; }
            if (/^\d+(?:\.\d+)?$/.test(w)) {
                if (frac !== null) frac += w.replace('.', ''); else { cur += parseFloat(w); seen = true; }
                continue;
            }
            if (frac !== null) { if (DIGIT_WORDS[w] !== undefined) { frac += DIGIT_WORDS[w]; seen = true; continue; } return null; }
            if (DIGIT_WORDS[w] !== undefined) { cur += DIGIT_WORDS[w]; seen = true; }
            else if (TEEN_WORDS[w] !== undefined) { cur += TEEN_WORDS[w]; seen = true; }
            else if (TENS_WORDS[w] !== undefined) { cur += TENS_WORDS[w]; seen = true; }
            else if (w === 'hundred') { cur = (cur || 1) * 100; seen = true; }
            else if (w === 'thousand') { total += (cur || 1) * 1000; cur = 0; seen = true; }
            else return null;
        }
        if (!seen) return null;
        var n = String(total + cur);
        return frac ? n + '.' + frac : n;
    }

    /** Phone numbers are said digit by digit: "zero two four double five ..." -> "024 55..." */
    function spokenDigits(text) {
        var tokens = normalize(text).split(' ').filter(Boolean), out = '', rep = 1, i, w;
        for (i = 0; i < tokens.length; i++) {
            w = tokens[i];
            if (w === 'double') { rep = 2; continue; }
            if (w === 'triple') { rep = 3; continue; }
            if (w === 'plus') { out += '+'; continue; }
            if (/^\d+$/.test(w)) { out += w; rep = 1; continue; }
            if (DIGIT_WORDS[w] !== undefined) { for (var r = 0; r < rep; r++) out += DIGIT_WORDS[w]; rep = 1; continue; }
            return null;
        }
        return out || null;
    }

    function titleCase(s) { return s.replace(/\b([a-z])([a-z']*)/g, function (_, a, b) { return a.toUpperCase() + b; }); }

    /** Turns dictated words into what belongs in a field. kind: email|tel|number|date|name|text */
    function cleanValue(raw, kind) {
        var v = String(raw || '').trim().replace(/[.!?]+$/, '');
        var n;
        if (kind === 'email') {
            return v.toLowerCase().replace(/\s+at\s+/g, '@').replace(/\s+dot\s+/g, '.').replace(/\s+underscore\s+/g, '_').replace(/\s+(?:dash|hyphen)\s+/g, '-').replace(/\s+/g, '');
        }
        if (kind === 'tel') { n = spokenDigits(v); return n === null ? v : n; }
        if (kind === 'number') { n = spokenNumber(v); return n === null ? v : n; }
        if (kind === 'date') {
            var d = new Date(); var low = v.toLowerCase();
            if (low === 'today') return iso(d);
            if (low === 'tomorrow') { d.setDate(d.getDate() + 1); return iso(d); }
            if (low === 'yesterday') { d.setDate(d.getDate() - 1); return iso(d); }
            var p = Date.parse(v);
            return isNaN(p) ? v : iso(new Date(p));
        }
        if (kind === 'name') return titleCase(v.toLowerCase());
        return v ? v.charAt(0).toUpperCase() + v.slice(1) : v;
        function iso(x) { return x.getFullYear() + '-' + ('0' + (x.getMonth() + 1)).slice(-2) + '-' + ('0' + x.getDate()).slice(-2); }
    }

    var DESTRUCTIVE = /\b(?:delete|remove|refund|void|logout|log out|sign out|destroy|wipe|reset|restore|clear all|deactivate|trash|purge|erase)\b|\/delete|\/refund|\/logout/i;
    var TILL_GUARDED = /\b(?:complete sale|pro ?forma|pay now|confirm payment|place order|process payment)\b/i;

    /** Everything that works on whatever page is open: filters, fields, clicks, reading. Returns {action,...} or null. */
    function parseInteract(heard) {
        var t = normalize(heard), m;
        if (!t) return null;
        if (/^(?:clear|reset|remove|show all)(?: all| the)?(?: filters?| filter)?$/.test(t) && /filter|show all/.test(t)) return { action: 'filter', arg: '' };
        if ((m = t.match(/^(?:filter|show only|show me only|narrow(?: it)?(?: down)? to)(?: the (?:list|table|page))?(?: by| for| to| on| with)?\s+(.+)$/))) return { action: 'filter', arg: m[1] };
        if ((m = t.match(/^(?:search|find)(?: in)? (?:the )?(?:menu|sidebar|navigation)(?: for)?\s+(.+)$/))) return { action: 'menusearch', arg: m[1] };
        if (/^(?:what fields(?: are (?:there|on (?:this|the) page))?|list (?:the )?fields|read (?:the )?form|which fields(?: are there)?|what do i (?:fill|need to fill)(?: in)?)$/.test(t)) return { action: 'fields' };
        if (/^(?:next|following) (?:field|input|box)$|^tab$/.test(t)) return { action: 'focus', arg: '+1' };
        if (/^(?:previous|last|back) (?:field|input|box)$/.test(t)) return { action: 'focus', arg: '-1' };
        if ((m = t.match(/^(?:focus|go to|jump to|move to|click)(?: on)?(?: the)? (.+?) (?:field|box|input)$/))) return { action: 'focus', arg: m[1] };
        if ((m = t.match(/^(?:clear|empty|erase|blank)(?: out)?(?: the)? (.+?) (?:field|box|input)$/))) return { action: 'clearfield', arg: m[1] };
        if (/^(?:submit|save|send)(?: (?:the|this|it))?(?: new)?(?: form| page| changes| record| entry| details| data| product| customer| supplier| category| staff| purchase| order| profile| settings| template| tax| discount| warehouse| batch| transfer| receipt)?$|^save (?:and|&) (?:close|continue|add another)$/.test(t)) return { action: 'submit' };
        if ((m = t.match(/^(?:fill in|fill out|fill|enter|type|write|input|put|set|update|change)(?: in)?(?: the)? (.+?) (?:with|as|to|is|equals|equal to|reads|says) (.+)$/))) return { action: 'field', field: m[1], value: m[2] };
        if ((m = t.match(/^(?:fill in|fill out|fill|enter|type|write|input) (.+)$/))) return { action: 'field', raw: m[1] };
        if ((m = t.match(/^(untick|uncheck|deselect|tick|check|select|turn on|turn off|enable|disable) (?:the )?(.+?)(?: check ?box| box| option| switch| toggle)?$/)) && /box|option|switch|toggle|^(?:tick|untick|uncheck)\b/.test(t) )
            return { action: 'check', arg: m[2], on: /^(?:tick|check|select|turn on|enable)$/.test(m[1]) };
        if ((m = t.match(/^(?:sort|order) (?:the )?(?:(?:table|list|rows|results) )?by (.+?)(?: (ascending|descending|a to z|z to a|highest first|lowest first|high to low|low to high|newest first|oldest first|biggest first|smallest first))?$/)))
            return { action: 'sort', col: m[1], dir: !m[2] ? '' : /^(?:descending|z to a|highest first|high to low|newest first|biggest first)$/.test(m[2]) ? 'desc' : 'asc' };
        if ((m = t.match(/^(?:read|what(?:'s| is) in) (?:the )?(?:first |top )?(\d+|a few|ten|five|three)? ?(?:table|list|rows|results|records|entries)$/))) return { action: 'readtable', arg: m[1] ? String(toNumber(m[1]) || parseInt(m[1], 10) || 5) : '10' };
        if ((m = t.match(/^(?:what(?:'s| is| are| were| was)|how (?:much|many)(?: (?:is|are|was|were))?) (?:the |my |our |we |in )*(.+?)(?: (?:do we have|have we|did we \w+|we have))?(?: (?:today|so far|right now|now))?$/)) && !/\b(?:this|that|page|time|date|day|you|i)\b/.test(m[1]))
            return { action: 'askstat', arg: m[1] };
        if (/^(?:read|tell me|give me) (?:the |a )?(?:summary|stats|statistics|numbers|figures|headlines?|overview)$/.test(t)) return { action: 'readpage', arg: 'stats' };
        if ((m = t.match(/^(?:click|press|tap|hit|push|activate)(?: on)?(?: the)? (.+?)(?: button| link| tab| icon| option)?$/))) return { action: 'click', arg: m[1], soft: false };
        if ((m = t.match(/^(?:open|show|view|go to|switch to|select|choose|edit)(?: the)? (.+?)(?: button| link| tab)?$/))) return { action: 'click', arg: m[1], soft: true };
        return null;
    }

    /** Which of several candidates best fits a spoken phrase? Returns {item, score, tie}. */
    function bestLabel(items, phrase, labelsOf) {
        var p = normalize(phrase), best = null, second = 0;
        if (!p) return { item: null, score: 0 };
        items.forEach(function (it) {
            var score = 0;
            labelsOf(it).forEach(function (l) {
                l = normalize(l); if (!l) return;
                var s;
                if (l === p) s = 1;
                else if (l.indexOf(p) !== -1 || (l.length > 2 && p.indexOf(l) !== -1)) s = 0.9 - Math.min(0.2, Math.abs(l.length - p.length) / 80);
                else s = 0.88 * fuzzy(p, l);
                if (s > score) score = s;
            });
            if (!best || score > best.score) { if (best) second = Math.max(second, best.score); best = { item: it, score: score }; }
            else second = Math.max(second, score);
        });
        if (!best) return { item: null, score: 0 };
        best.tie = best.score < 1 && second >= best.score - 0.02 && best.score > 0;
        return best;
    }

    /** What the app understands, grouped; every non-page example is parsed by a test so docs cannot drift. */
    var GUIDE = [
        { group: 'Move around', examples: ['go back', 'go forward', 'refresh', 'scroll down', 'scroll up', 'scroll to the top', 'scroll to the bottom', 'next page', 'previous page', 'page 3'] },
        { group: 'On any list or page', examples: ['search for soap', 'search customers for kofi', 'filter by completed', 'filter status refunded', 'clear filter', 'clear search', 'search the menu for stock', 'export csv', 'export pdf', 'print this page'] },
        { group: 'Describe and read aloud', examples: ['what is this page', 'read the page', 'read the table', 'read the first 5 rows', 'read the summary', 'stop reading'] },
        { group: 'Fill in forms', examples: ['what fields', 'fill name with Kofi Mensah', 'enter phone zero two four five five', 'set price to twenty five', 'type email kofi at example dot com', 'next field', 'previous field', 'go to price field', 'clear name field', 'tick active box', 'untick active box', 'submit', 'save product'] },
        { group: 'Press buttons and tabs', examples: ['click add product', 'press new customer', 'tap export'] },
        { group: 'Display', examples: ['dark mode', 'light mode', 'toggle theme', 'collapse the menu', 'full screen'] },
        { group: 'Dashboard', examples: ['low stock', 'out of stock', 'ask assistant how are my sales today'] },
        { group: 'Sales screen: build the cart', examples: ['add two blue soap', 'add water', 'give me two soap and three water', 'one more water', 'change water to five', 'undo', 'sort by selling price highest first', 'make it two', 'I want 2 of the rice', 'sell 3 rice to the cart', 'remove soap', 'scan barcode 6001234567890', 'open the cart', 'close the cart', 'total', 'clear the cart'] },
        { group: 'Sales screen: checkout', examples: ['checkout', 'select customer', 'no tax', 'tax vat', 'no discount', 'discount staff', 'pay with cash', 'pay with mobile money', 'exact amount', 'amount paid fifty', 'complete sale', 'pro forma', 'confirm', 'cancel'] },
        { group: 'Voice control', examples: ['help', 'stop listening', 'log out', 'voice replies on', 'voice replies off', 'repeat that', 'how many orders', 'what are the sales', 'type a command', 'use offline speech', 'use online speech'] }
    ];

    var core = { parseInteract: parseInteract, cleanValue: cleanValue, spokenNumber: spokenNumber, spokenDigits: spokenDigits, bestLabel: bestLabel, DESTRUCTIVE: DESTRUCTIVE, normalize: normalize, stripFiller: stripFiller, similarity: similarity, speakable: speakable, fuzzy: fuzzy, phoneticWord: phoneticWord, phoneticKey: phoneticKey, repairSpeech: repairSpeech, candidates: candidates, matchNavigation: matchNavigation, closestNavigation: closestNavigation, parseUtility: parseUtility, parseTill: parseTill, parsePageControl: parsePageControl, parseAmount: parseAmount, matchProduct: matchProduct, toNumber: toNumber, GUIDE: GUIDE, boot: function () {} };

    // ---------- browser UI ----------
    if (typeof document === 'undefined') return core;

    var GUIDE = core.GUIDE;
    var parsePageControl = core.parsePageControl;
    var KEY_ON = 'voiceNavOn', KEY_CONSENT = 'voiceNavConsent', KEY_SPEAK = 'voiceNavSpeak', KEY_LOCAL = 'voiceNavLocal', KEY_LASTMODE = 'voiceNavLastMode';
    function store(get, k, v) {
        try { if (get) return localStorage.getItem(k); if (v === null) localStorage.removeItem(k); else localStorage.setItem(k, v); } catch (e) {}
        return null;
    }

    core.boot = function () {
        var holder = document.getElementById('voiceNavData');
        if (!holder || document.getElementById('voiceNavBtn')) return;
        var Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
        var hasRec = !!Rec, canVosk = false;    // without any engine the button opens the typed-command box instead
        var data;
        try { data = JSON.parse(holder.textContent); } catch (e) { return; }
        var commands = data.commands || [];
        var offline = data.offline || {};
        var AudioCtx = window.AudioContext || window.webkitAudioContext;
        canVosk = !!(offline.engine && offline.worker && offline.model && AudioCtx && window.WebAssembly && navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
        hasRec = hasRec || canVosk;
        var rec = null, listening = false, wantOn = false, restartTimer = null;

        var btn = document.createElement('button');
        btn.id = 'voiceNavBtn'; btn.type = 'button';
        btn.className = 'voice-nav-btn';
        btn.setAttribute('aria-pressed', 'false');
        btn.setAttribute('aria-label', 'Voice control (Alt+Shift+V)');
        btn.title = 'Voice control (Alt+Shift+V)';
        // Inline SVG: does not depend on any icon font being available.
        btn.innerHTML = '<svg class="voice-nav-icon" viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" focusable="false">' +
            '<path fill="currentColor" d="M12 14a3.5 3.5 0 0 0 3.5-3.5v-5a3.5 3.5 0 1 0-7 0v5A3.5 3.5 0 0 0 12 14z"/>' +
            '<path fill="currentColor" d="M18.5 10.5a1 1 0 1 0-2 0 4.5 4.5 0 0 1-9 0 1 1 0 1 0-2 0 6.5 6.5 0 0 0 5.5 6.42V19H9.5a1 1 0 1 0 0 2h5a1 1 0 1 0 0-2H13v-2.08a6.5 6.5 0 0 0 5.5-6.42z"/>' +
            '</svg><span class="voice-nav-label">Voice</span>';
        if (!hasRec) { btn.title = 'Type a command (Alt+Shift+K)'; btn.setAttribute('aria-label', 'Type a command (Alt+Shift+K)'); btn.querySelector('.voice-nav-label').textContent = 'Type'; }
        var live = document.createElement('div');
        live.className = 'voice-nav-status'; live.setAttribute('role', 'status'); live.setAttribute('aria-live', 'polite'); live.hidden = true;
        document.body.appendChild(btn); document.body.appendChild(live);

        // ----- Spoken replies (text-to-speech), opt-in, remembered per browser -----
        var synth = window.speechSynthesis, canSpeak = !!(synth && window.SpeechSynthesisUtterance);
        var speakOn = canSpeak && store(true, KEY_SPEAK) === '1';
        var speaking = false, mutedUntil = 0, lastMessage = '';
        var speakBtn = null;
        // Words the app said aloud in the last 20 s: a transcript made mostly of them is the speaker, not the user.
        var spokenLog = [];
        function noteSpoken(text) {
            spokenLog.push({ t: Date.now(), w: normalize(text).split(' ') });
            spokenLog = spokenLog.filter(function (x) { return Date.now() - x.t < 20000; }).slice(-8);
        }
        function isEcho(text) {
            var words = normalize(text).split(' ').filter(Boolean);
            if (words.length < 4) return false;
            var heard = {};
            spokenLog.forEach(function (x) { if (Date.now() - x.t < 20000) x.w.forEach(function (w) { heard[w] = 1; }); });
            var hit = words.filter(function (w) { return heard[w]; }).length;
            return hit / words.length >= 0.8;
        }
        var TAIL_MS = 350;                                   // quiet moment after our own voice stops (the speaker's tail)
        // Some browsers never fire the "finished speaking" event (long text, background tab). Without a deadline the app
        // would stay deaf for good, so "speaking" expires after the time the text should take.
        var speakDeadline = 0;
        function speakFor(text) { speakDeadline = Date.now() + 1500 + text.length * 80; }
        function listenBlocked() {                                                   // never act on our own voice
            if (speaking && Date.now() > speakDeadline) speaking = false;
            return speaking || Date.now() < mutedUntil;
        }
        function speakOut(text, force) {
            var spoken = speakable(text);
            if (!canSpeak || !spoken || !(speakOn || force)) return;
            if (/^Didn.t catch/.test(text)) return;          // never speak error prompts: the mic would hear them and loop
            noteSpoken(spoken);
            try {
                synth.cancel();
                var u = new window.SpeechSynthesisUtterance(spoken);
                u.lang = document.documentElement.lang || navigator.language || 'en';
                u.rate = 1; u.pitch = 1;
                u.onstart = function () { speaking = true; };
                speakFor(spoken);
                var done = function () { speaking = false; mutedUntil = Date.now() + TAIL_MS; };
                u.onend = done; u.onerror = done;
                mutedUntil = Date.now() + TAIL_MS + 800 + spoken.length * 70;     // safety net if end events never arrive
                synth.speak(u);
            } catch (e) { speaking = false; }
        }
        // Long text (page descriptions, tables): spoken as a queue of sentences so no engine cuts it off.
        function speakLong(text) {
            var clean = speakable(text, 2500);
            if (!canSpeak || !clean) return;
            noteSpoken(clean);
            var parts = clean.match(/(?:[^.!?]|[.!?](?!\s|$))+[.!?]*\s*/g) || [clean], chunks = [], cur = '';
            parts.forEach(function (p) { if ((cur + p).length > 180 && cur) { chunks.push(cur); cur = p; } else cur += p; });
            if (cur.trim()) chunks.push(cur);
            try {
                synth.cancel();
                chunks.forEach(function (c, i) {
                    var u = new window.SpeechSynthesisUtterance(c.trim());
                    u.lang = document.documentElement.lang || navigator.language || 'en';
                    u.onstart = function () { speaking = true; };
                    var last = i === chunks.length - 1;
                    u.onend = u.onerror = function () { if (last) { speaking = false; mutedUntil = Date.now() + TAIL_MS; } };
                    synth.speak(u);
                });
                speaking = true; speakFor(clean); mutedUntil = Date.now() + TAIL_MS + 800 + clean.length * 70;
            } catch (e) { speaking = false; }
        }
        function hush() { try { if (synth) synth.cancel(); } catch (e) {} speaking = false; mutedUntil = Date.now() + 300; }
        function setSpeak(on, announce) {
            speakOn = !!on && canSpeak;
            store(false, KEY_SPEAK, speakOn ? '1' : '0');
            if (speakBtn) {
                speakBtn.setAttribute('aria-pressed', speakOn ? 'true' : 'false');
                speakBtn.classList.toggle('is-on', speakOn);
                var tip = speakOn ? 'Spoken replies on (click to mute)' : 'Spoken replies off (click to turn on)';
                speakBtn.title = tip; speakBtn.setAttribute('aria-label', tip);
            }
            if (announce) { say(speakOn ? 'Spoken replies on' : 'Spoken replies off', 'ok'); if (speakOn) speakOut('Spoken replies on'); else if (synth) synth.cancel(); }
        }
        if (canSpeak) {
            speakBtn = document.createElement('button');
            speakBtn.id = 'voiceNavSpeakBtn'; speakBtn.type = 'button'; speakBtn.className = 'voice-nav-speak';
            speakBtn.innerHTML = '<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false">' +
                '<path fill="currentColor" d="M3 10v4a1 1 0 0 0 1 1h3l4.3 3.6a1 1 0 0 0 1.7-.77V6.17a1 1 0 0 0-1.7-.77L7 9H4a1 1 0 0 0-1 1z"/>' +
                '<path class="voice-nav-waves" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" d="M16 9a4.5 4.5 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11"/></svg>';
            document.body.appendChild(speakBtn);
            speakBtn.addEventListener('click', function () { setSpeak(!speakOn, true); });
            setSpeak(speakOn, false);
        }

        var hideTimer = null;
        function say(msg, kind, sticky) {
            if (!/^Listening/.test(msg)) { lastMessage = msg; speakOut(msg); }
            live.removeAttribute('aria-hidden');
            live.textContent = msg; live.hidden = false;
            live.className = 'voice-nav-status' + (kind ? ' is-' + kind : '');
            clearTimeout(hideTimer);
            if (!sticky) hideTimer = setTimeout(function () { live.hidden = true; }, Math.max(3500, Math.min(20000, msg.length * 55)));
        }
        // Live "what I'm hearing" text while you speak (visual only: not announced, not spoken)
        function hearing(text) {
            live.setAttribute('aria-hidden', 'true');
            live.textContent = '\u201c' + text + '\u2026\u201d'; live.hidden = false; live.className = 'voice-nav-status is-hearing';
            clearTimeout(hideTimer);
        }
        function setUI(on) {
            btn.classList.toggle('is-listening', on);
            btn.setAttribute('aria-pressed', on ? 'true' : 'false');
        }

        function showHelp() {
            var old = document.getElementById('voiceNavHelp'); if (old) { old.remove(); return; }
            var box = document.createElement('div');
            box.id = 'voiceNavHelp'; box.className = 'voice-nav-help'; box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', 'Voice commands');
            var h = document.createElement('h2'); h.textContent = 'What you can say'; box.appendChild(h);
            function section(title, items) {
                var h3 = document.createElement('h3'); h3.textContent = title; box.appendChild(h3);
                var ul = document.createElement('ul');
                items.forEach(function (txt) { var li = document.createElement('li'); li.textContent = txt; ul.appendChild(li); });
                box.appendChild(ul);
            }
            section('Go to a page (say \u201cgo to\u201d or \u201copen\u201d first)', commands.map(function (c) { return c.phrases[0]; }));
            GUIDE.forEach(function (g) { section(g.group, g.examples.map(function (e) { return '\u201c' + e + '\u201d'; })); });
            var p2 = document.createElement('p');
            p2.className = 'voice-nav-note';
            p2.textContent = 'Completing a sale, a pro forma, clearing the cart, submitting a form and logging out always ask you to confirm. Delete and refund can\u2019t be done by voice, and passwords can\u2019t be spoken. It tolerates accents: words that sound alike are understood. No speech service? Press Alt+Shift+K to type the same commands.';
            box.appendChild(p2);
            var close = document.createElement('button'); close.type = 'button'; close.textContent = 'Close';
            close.addEventListener('click', function () { box.remove(); }); box.appendChild(close);
            document.body.appendChild(box); close.focus({ preventScroll: true }); box.scrollTop = 0;
        }


        function runUtility(u) {
            switch (u.action) {
                case 'back': say('Going back'); history.back(); break;
                case 'forward': say('Going forward'); history.forward(); break;
                case 'reload': say('Refreshing'); location.reload(); break;
                case 'scroll':
                    if (u.arg === 'top') window.scrollTo({ top: 0, behavior: 'smooth' });
                    else if (u.arg === 'bottom') window.scrollTo({ top: document.body.scrollHeight, behavior: 'smooth' });
                    else window.scrollBy({ top: (u.arg === 'up' ? -1 : 1) * Math.round(window.innerHeight * 0.8), behavior: 'smooth' });
                    break;
                case 'stop': stop(true); say('Voice control off'); break;
                case 'help': showHelp(); break;
                case 'speak':
                    if (!canSpeak) { say('This browser cannot speak replies', 'warn'); break; }
                    setSpeak(u.arg === 'on', true); break;
                case 'repeat':
                    if (!lastMessage) { say('Nothing to repeat yet', 'warn'); break; }
                    if (!canSpeak) { say(lastMessage); break; }
                    speakOut(lastMessage, true); break;
                case 'print': say('Printing'); window.print(); break;
                case 'checkout':
                    var c = document.getElementById('openCheckoutBtn');
                    if (c) { c.click(); say('Opening checkout'); } else say('Checkout is only available on the sales screen', 'warn');
                    break;
                case 'search': doSearch(u.arg); break;
                case 'cartview':
                    if (!window.POSCart) { say('There is no cart on this page', 'warn'); break; }
                    u.arg === 'close' ? window.POSCart.close() : window.POSCart.open();
                    say(u.arg === 'close' ? 'Cart closed' : 'Cart open', 'ok'); break;
                case 'menusearch': runInteract(u); break;
                case 'logout': doLogout(); break;
                case 'describe': readAloud(describePage()); break;
                case 'readpage': readPage(u.arg); break;
                case 'hush': hush(); say('Stopped reading'); break;
                case 'typebox': showTypeBox(); break;
                case 'speechmode': setSpeechMode(u.arg); break;
            }
        }



        // ===== Whole-app control: fields, filters, clicks, reading, log out =====
        function visible(el) { return !!(el && (el.offsetParent !== null || (el.getClientRects && el.getClientRects().length)) && getComputedStyle(el).visibility !== 'hidden'); }
        function isChrome(el) { return !!el.closest('.main-sidebar, #sidebarMenu, .navbar-pro, .voice-nav-help, .voice-nav-btn, .voice-nav-speak, .voice-nav-status, #voiceNavType, .modal-backdrop'); }
        function topModal() { var m = document.querySelectorAll('.modal.show'); return m.length ? m[m.length - 1] : null; }
        function scope() { return topModal() || document; }
        function pageHeading() {
            var hs = document.querySelectorAll('.content-wrapper h1, .wrapper h1, h1');
            for (var i = 0; i < hs.length; i++) if (visible(hs[i]) && !isChrome(hs[i]) && hs[i].textContent.trim()) return hs[i];
            return null;
        }
        function headingText() { var h = pageHeading(); return h ? h.textContent.replace(/\s+/g, ' ').trim() : (document.title || '').replace(/\s*[-|\u2013].*$/, '').trim(); }
        function subtitleText() {
            var h = pageHeading(); if (!h) return '';
            var holder = h.parentElement, i, el;
            for (i = 0; holder && i < 2; i++, holder = holder.parentElement) {
                el = holder.querySelector('p, .text-muted, small, [class*="subtitle"], [class*="sub"]');
                if (el && el !== h && !h.contains(el) && visible(el) && el.textContent.trim().length > 8) return el.textContent.replace(/\s+/g, ' ').trim();
            }
            return '';
        }

        function labelFor(el) {
            var out = [], lab = null;
            if (el.id) lab = document.querySelector('label[for="' + (window.CSS && CSS.escape ? CSS.escape(el.id) : el.id) + '"]');
            if (!lab) lab = el.closest('label');
            if (!lab) { var g = el.closest('.form-check, .mb-3, .form-group, .col, [class*="col-"], .field, .form-floating'); if (g) lab = g.querySelector('label'); }
            if (lab) out.push(lab.textContent.replace(/[*:]/g, ' ').replace(/\s+/g, ' ').trim());
            ['aria-label', 'placeholder', 'title'].forEach(function (a) { var v = el.getAttribute(a); if (v) out.push(v.replace(/[.\u2026*:]+$/, '')); });
            if (el.name) out.push(el.name.replace(/^id_/, '').replace(/[_\-\[\]]+/g, ' '));
            if (el.id) out.push(el.id.replace(/^id_/, '').replace(/[_\-]+/g, ' ').replace(/([a-z])([A-Z])/g, '$1 $2'));
            return out.filter(Boolean);
        }
        function formFields(includeChecks) {
            var list = scope().querySelectorAll('input, select, textarea'), out = [];
            for (var i = 0; i < list.length; i++) {
                var el = list[i], type = (el.type || '').toLowerCase();
                if (isChrome(el) || el.disabled || el.readOnly && type !== 'checkbox' || !visible(el)) continue;
                if (/^(hidden|submit|button|reset|image|file|password|search)$/.test(type)) continue;
                if (el.name === 'search' || el.name === 'q' || /^search/i.test(el.getAttribute('placeholder') || '')) continue;   // list search boxes are \u201csearch\u201d, not form fields
                var isCheck = type === 'checkbox' || type === 'radio';
                if (isCheck !== !!includeChecks) continue;
                var labels = labelFor(el);
                if (!labels.length) continue;
                out.push({ el: el, label: labels[0], labels: labels, type: type });
            }
            return out;
        }
        function fieldKind(f) {
            var key = normalize(f.labels.join(' ')), t = f.type;
            if (t === 'email' || /\bemail\b/.test(key)) return 'email';
            if (t === 'tel' || /\b(?:phone|mobile|telephone|tel|contact number|whatsapp)\b/.test(key)) return 'tel';
            if (t === 'number' || /\b(?:price|amount|quantity|qty|cost|stock|rate|percent|percentage|discount|salary|reorder|level|total|paid)\b/.test(key)) return 'number';
            if (t === 'date' || /\b(?:date|expiry|expires)\b/.test(key)) return 'date';
            if (/\b(?:name|city|town|company|supplier|title|region|country)\b/.test(key)) return 'name';
            return 'text';
        }
        function setNative(el, value) {
            var proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : el.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
            var d = Object.getOwnPropertyDescriptor(proto, 'value');
            if (d && d.set) d.set.call(el, value); else el.value = value;
            ['input', 'keyup', 'change'].forEach(function (n) { el.dispatchEvent(new Event(n, { bubbles: true })); });
        }
        function choose(f, spoken) {
            var sel = f.el, opts = Array.prototype.slice.call(sel.options).filter(function (o) { return o.value !== '' || o.text.trim(); });
            var r = bestLabel(opts, spoken, function (o) { return [o.text]; });
            if (!r.item || r.score < 0.7) return null;
            return r.item;
        }
        function fillField(f, spoken) {
            var el = f.el;
            if (el.tagName === 'SELECT') {
                var opt = choose(f, spoken);
                if (!opt) { say('No option \u201c' + spoken + '\u201d in ' + f.label + '. Options: ' + Array.prototype.slice.call(el.options).map(function (o) { return o.text.trim(); }).filter(Boolean).slice(0, 8).join(', '), 'warn'); return true; }
                setNative(el, opt.value); say(f.label + ': ' + opt.text.trim(), 'ok'); return true;
            }
            var v = cleanValue(spoken, fieldKind(f));
            setNative(el, v); el.focus({ preventScroll: false });
            say(f.label + ' set to ' + v, 'ok'); return true;
        }
        function splitFieldValue(fields, raw) {
            var words = normalize(raw).split(' '), best = null;
            for (var n = Math.min(3, words.length - 1); n >= 1; n--) {
                var phrase = words.slice(0, n).join(' '), r = bestLabel(fields, phrase, function (f) { return f.labels; });
                if (r.item && r.score >= 0.8 && (!best || r.score > best.score + 0.05)) best = { f: r.item, score: r.score, value: words.slice(n).join(' ') };
            }
            return best;
        }
        function describeFields(fields) { return fields.slice(0, 12).map(function (f) { return f.label; }).join(', '); }

        function formOf(el) { return el && (el.form || el.closest('form')); }
        function mainForm() {
            var forms = scope().querySelectorAll('form'), best = null, bestN = 0;
            for (var i = 0; i < forms.length; i++) {
                var f = forms[i];
                if (isChrome(f) || !visible(f) || (f.method || '').toLowerCase() === 'get' && f.querySelectorAll('input:not([type=hidden]), select, textarea').length < 3) continue;
                var n = f.querySelectorAll('input:not([type=hidden]), select, textarea').length;
                if (n > bestN) { best = f; bestN = n; }
            }
            return best;
        }

        // ---- search & filter ----
        function listSearchInput() {
            var list = scope().querySelectorAll('input[name=search], input[name=q], input[type=search], #searchInput, input[placeholder*="earch" i], input[placeholder*="ilter" i]');
            for (var i = 0; i < list.length; i++) { if (visible(list[i]) && !list[i].disabled && !isChrome(list[i])) return list[i]; }
            return null;
        }
        function tableRows() {
            var tables = Array.prototype.slice.call(scope().querySelectorAll('table')).filter(function (t) { return visible(t) && !isChrome(t) && t.tBodies.length; });
            tables.sort(function (a, b) { return b.rows.length - a.rows.length; });
            return tables[0] ? { table: tables[0], rows: Array.prototype.slice.call(tables[0].tBodies[0].rows) } : null;
        }
        function filterRowsLocally(q) {
            var t = tableRows(); if (!t) return false;
            var low = q.toLowerCase(), shown = 0;
            t.rows.forEach(function (r) { var ok = !low || r.innerText.toLowerCase().indexOf(low) !== -1; r.style.display = ok ? '' : 'none'; if (ok) shown++; });
            say(q ? shown + ' row' + (shown === 1 ? '' : 's') + ' match \u201c' + q + '\u201d' : 'Filter cleared', shown || !q ? 'ok' : 'warn');
            return true;
        }
        function applySearch(input, q) {
            input.focus({ preventScroll: true });
            setNative(input, q);
            var t = tableRows(), hidden = t && t.rows.some(function (r) { return r.style.display === 'none'; });
            var form = formOf(input);
            // A live filter reacted by hiding rows; otherwise the page filters on the server: submit its GET form.
            if (!hidden && form && (form.method || 'get').toLowerCase() === 'get' && !input.hasAttribute('data-keyup-action')) {
                if (form.requestSubmit) form.requestSubmit(); else form.submit();
            }
        }
        function doSearch(q) {
            var input = listSearchInput();
            if (input) { applySearch(input, q); say(q ? 'Searching for \u201c' + q + '\u201d' : 'Search cleared', 'ok'); return true; }
            if (filterRowsLocally(q)) return true;
            say('Nothing to search on this page', 'warn'); return true;
        }
        // "show only low stock" / "out of stock" / "healthy": match the coloured status badges in the rows, not the words in names
        var STOCK_WORDS = [
            [/^(?:low(?: stock)?|running (?:low|out)|almost out|nearly out|low on stock)$/, 'low'],
            [/^(?:out(?: of stock)?|sold out|empty|none left|no stock|zero stock)$/, 'out'],
            [/^(?:in stock|healthy|available|well stocked|good stock)$/, 'healthy']
        ];
        function filterByBadge(arg) {
            var word = null; STOCK_WORDS.forEach(function (p) { if (p[0].test(normalize(arg))) word = p[1]; });
            var t = word && tableRows(); if (!t) return false;
            var badgeOf = function (r) { return Array.prototype.map.call(r.querySelectorAll('.badge'), function (b) { return b.textContent.trim().toLowerCase(); }); };
            if (!t.rows.some(function (r) { return badgeOf(r).length; })) return false;     // this page has no status badges
            var shown = 0;
            t.rows.forEach(function (r) { var ok = badgeOf(r).indexOf(word) !== -1; r.style.display = ok ? '' : 'none'; if (ok) shown++; });
            say(shown + ' row' + (shown === 1 ? '' : 's') + ' marked \u201c' + word + '\u201d', shown ? 'ok' : 'warn');
            return true;
        }
        function doFilter(arg) {
            if (arg && filterByBadge(arg)) return true;
            if (!arg) {
                var shownAgain = tableRows(); if (shownAgain) shownAgain.rows.forEach(function (r) { r.style.display = ''; });   // undo row filters we applied
                var si = listSearchInput(); var sels = scope().querySelectorAll('select');
                if (si && si.value) { applySearch(si, ''); }
                var reset = Array.prototype.slice.call(scope().querySelectorAll('a, button')).filter(function (a) { return visible(a) && !isChrome(a) && /^(?:clear|reset)(?: filters?)?$/i.test(a.textContent.trim()); })[0];
                if (reset) { reset.click(); say('Filters cleared', 'ok'); return true; }
                if (!si && !tableRows() && !sels.length) { say('No filters on this page', 'warn'); return true; }
                if (!si) filterRowsLocally('');
                say('Filters cleared', 'ok'); return true;
            }
            // 1) "<filter name> <value>" matching a drop-down on the page, 2) otherwise treat it as a search.
            var selects = formFields(false).filter(function (f) { return f.el.tagName === 'SELECT'; });
            var words = normalize(arg).split(' '), n, hit = null;
            for (n = Math.min(3, words.length - 1); n >= 1 && !hit; n--) {
                var r = bestLabel(selects, words.slice(0, n).join(' '), function (f) { return f.labels; });
                if (r.item && r.score >= 0.8) { var opt = choose(r.item, words.slice(n).join(' ')); if (opt) hit = { f: r.item, opt: opt }; }
            }
            if (!hit && selects.length) {          // "filter completed": any drop-down having that option
                var all = normalize(arg);
                selects.forEach(function (f) { if (!hit) { var o = choose(f, all); if (o && o.value !== '') hit = { f: f, opt: o }; } });
            }
            if (hit) {
                setNative(hit.f.el, hit.opt.value);
                var form = formOf(hit.f.el);
                if (form && (form.method || 'get').toLowerCase() === 'get' && !hit.f.el.hasAttribute('data-change-action') && !hit.f.el.hasAttribute('data-submit-on-change')) { if (form.requestSubmit) form.requestSubmit(); else form.submit(); }
                say('Filtered: ' + hit.f.label + ' = ' + hit.opt.text.trim(), 'ok'); return true;
            }
            return doSearch(arg);
        }

        // ---- clicking visible controls by their label ----
        function controls() {
            var list = scope().querySelectorAll('a[href], button, [role=button], [role=tab], input[type=submit], input[type=button], .nav-link[data-bs-toggle]');
            var out = [];
            for (var i = 0; i < list.length; i++) {
                var el = list[i]; if (isChrome(el) || !visible(el) || el.disabled) continue;
                var text = (el.getAttribute('aria-label') || el.getAttribute('title') || el.value || el.textContent || '').replace(/\s+/g, ' ').trim();
                if (!text || text.length > 60) continue;
                out.push({ el: el, text: text, labels: [text, el.textContent.replace(/\s+/g, ' ').trim(), el.getAttribute('title') || ''] });
            }
            return out;
        }
        function guardFor(c) {
            var el = c.el, blob = c.text + ' ' + (el.getAttribute('href') || '') + ' ' + (el.className || '') + ' ' + (el.id || '') + ' ' + ((formOf(el) || {}).action || '');
            if (DESTRUCTIVE.test(blob)) return 'destructive';
            if (el.id === 'completeSaleBtn' || TILL_GUARDED.test(c.text)) return 'till';
            return '';
        }
        function runClick(arg, soft) {
            var cs = controls(), r = bestLabel(cs, arg, function (c) { return c.labels; });
            if (!r.item || r.score < (soft ? 0.78 : 0.7)) return soft ? false : { msg: 'I can\u2019t see a button called \u201c' + arg + '\u201d here.', kind: 'warn', rank: 2 };
            if (r.tie) {
                var near = cs.filter(function (c) { return bestLabel([c], arg, function (x) { return x.labels; }).score >= r.score - 0.02; }).map(function (c) { return c.text; });
                var uniq = near.filter(function (x, i) { return near.indexOf(x) === i; });
                if (uniq.length > 1) return { msg: 'Which one: ' + uniq.slice(0, 4).join(' or ') + '?', kind: 'warn', rank: 2 };
            }
            var c = r.item, why = guardFor(c);
            if (why === 'destructive') { say('I won\u2019t \u201c' + c.text + '\u201d by voice. Do that one by hand.', 'warn'); return true; }
            if (why === 'till') { say('Use the till commands for that, e.g. \u201ccomplete sale\u201d.', 'warn'); return true; }
            var isSubmit = (c.el.type === 'submit') || (c.el.tagName === 'BUTTON' && !c.el.getAttribute('type') && formOf(c.el));
            if (isSubmit) { askConfirm('submit', 'Press \u201c' + c.text + '\u201d?', 'This will submit the form.', function () { c.el.click(); say('Done: ' + c.text, 'ok'); }); return true; }
            c.el.click(); say('Pressed ' + c.text, 'ok'); return true;
        }

        // ---- forms ----
        function runInteract(c) {
            switch (c.action) {
                case 'filter': return doFilter(c.arg);
                case 'menusearch': {
                    var si = document.getElementById('sidebarSearch');
                    if (!si) { say('No menu search here', 'warn'); return true; }
                    setNative(si, c.arg); say('Searching the menu for \u201c' + c.arg + '\u201d', 'ok'); return true;
                }
                case 'fields': {
                    var fs = formFields(false).concat(formFields(true));
                    if (!fs.length) { say('There is no form on this page', 'warn'); return true; }
                    var text = 'Fields: ' + describeFields(fs) + '. Say, for example, \u201cfill ' + fs[0].label.toLowerCase() + ' with \u2026\u201d, then \u201csubmit\u201d.';
                    say(text); if (canSpeak) speakLong(text, true); return true;
                }
                case 'focus': {
                    var all = formFields(false).concat(formFields(true)).sort(function (a, b) { return (a.el.compareDocumentPosition(b.el) & 4) ? -1 : 1; });
                    if (!all.length) { say('No fields on this page', 'warn'); return true; }
                    var target = null;
                    if (c.arg === '+1' || c.arg === '-1') {
                        var idx = all.map(function (f) { return f.el; }).indexOf(document.activeElement);
                        idx = idx === -1 ? (c.arg === '+1' ? 0 : all.length - 1) : (idx + (c.arg === '+1' ? 1 : -1) + all.length) % all.length;
                        target = all[idx];
                    } else { var r = bestLabel(all, c.arg, function (f) { return f.labels; }); if (r.item && r.score >= 0.7) target = r.item; }
                    if (!target) return { msg: 'No field called \u201c' + c.arg + '\u201d. Say \u201cwhat fields\u201d.', kind: 'warn', rank: 2 };
                    target.el.focus(); target.el.scrollIntoView({ block: 'center', behavior: 'smooth' }); say(target.label, 'ok'); return true;
                }
                case 'field': {
                    var fields = formFields(false);
                    if (!fields.length) return { msg: 'There is no form to fill on this page.', kind: 'warn', rank: 1 };
                    var f, value;
                    if (c.field) {
                        var rr = bestLabel(fields, c.field, function (x) { return x.labels; });
                        if (!rr.item || rr.score < 0.7) return { msg: 'No field called \u201c' + c.field + '\u201d. Fields: ' + describeFields(fields), kind: 'warn', rank: 2 };
                        f = rr.item; value = c.value;
                    } else {
                        var sp = splitFieldValue(fields, c.raw);
                        if (!sp) return { msg: 'Say which field, e.g. \u201cfill name with Kofi\u201d. Fields: ' + describeFields(fields), kind: 'warn', rank: 2 };
                        f = sp.f; value = sp.value;
                    }
                    if (/password/i.test(f.labels.join(' '))) { say('Passwords can\u2019t be spoken. Type it.', 'warn'); return true; }
                    return fillField(f, value);
                }
                case 'clearfield': {
                    var cf = formFields(false), rc = bestLabel(cf, c.arg, function (x) { return x.labels; });
                    if (!rc.item || rc.score < 0.7) return { msg: 'No field called \u201c' + c.arg + '\u201d.', kind: 'warn', rank: 2 };
                    setNative(rc.item.el, ''); say(rc.item.label + ' cleared', 'ok'); return true;
                }
                case 'check': {
                    var checks = formFields(true), rk = bestLabel(checks, c.arg, function (x) { return x.labels; });
                    if (!rk.item || rk.score < 0.75) return false;
                    var el = rk.item.el;
                    if (el.type === 'radio') { if (!el.checked) el.click(); } else if (el.checked !== c.on) el.click();
                    say(rk.item.label + (c.on ? ' ticked' : ' unticked'), 'ok'); return true;
                }
                case 'submit': {
                    var form = mainForm();
                    if (!form) { say('There is no form to submit on this page', 'warn'); return true; }
                    var blob = (form.action || '') + ' ' + (form.id || '') + ' ' + (form.className || '');
                    if (DESTRUCTIVE.test(blob)) { say('I won\u2019t submit that form by voice.', 'warn'); return true; }
                    var req = Array.prototype.slice.call(form.querySelectorAll('[required]')).filter(function (e) { return visible(e) && !e.value && e.type !== 'checkbox'; });
                    if (req.length) { req[0].focus(); say('Fill in ' + (labelFor(req[0])[0] || 'the required field') + ' first', 'warn'); return true; }
                    var title = headingText() || 'this form';
                    askConfirm('submit', 'Submit \u201c' + title + '\u201d?', 'It will be saved.', function () {
                        if (form.requestSubmit) form.requestSubmit(); else form.submit();
                        say('Submitting\u2026', 'ok');
                    });
                    return true;
                }
                case 'click': return runClick(c.arg, c.soft);
                case 'askstat': return askStat(c.arg);
                case 'sort': return sortTable(c.col, c.dir);
                case 'readtable': readTable(parseInt(c.arg, 10) || 10); return true;
            }
            return false;
        }

        // ---- describing and reading the page ----
        function describePage() {
            var path = location.pathname, desc = '';
            commands.forEach(function (cmd) { if (cmd.url === path && cmd.description) desc = cmd.description; });
            if (!desc && /\/(?:update|edit)[-_/]/.test(path)) desc = 'A form for changing an existing record.';
            var h = headingText(), sub = subtitleText();
            var text = h ? h + '. ' : '';
            text += desc || sub || 'I don\u2019t have a description for this page.';
            var fs = formFields(false);
            if (fs.length) text += ' It has a form with ' + fs.length + ' field' + (fs.length === 1 ? '' : 's') + ': ' + describeFields(fs) + '.';
            else if (listSearchInput()) text += ' You can say \u201csearch for\u201d followed by a name to filter it.';
            text += ' Say \u201cread the page\u201d for what is on it.';
            return text;
        }
        function statLines() {
            var els = scope().querySelectorAll('[class*="stat"], [class*="kpi"], [class*="summary-card"], [class*="metric"], .db-card, [class*="info-box"]'), out = [], seen = {};
            for (var i = 0; i < els.length && out.length < 8; i++) {
                var el = els[i]; if (isChrome(el) || !visible(el) || el.querySelector('table, form')) continue;
                var lines = el.innerText.split('\n').map(function (x) { return x.trim(); }).filter(Boolean);
                if (lines.length < 2 || lines.length > 4 || el.innerText.length > 80) continue;
                var line = lines.slice(0, 3).join(': ');
                if (!seen[line]) { seen[line] = 1; out.push(line); }
            }
            return out;
        }
        function tableSummary(limit) {
            var t = tableRows(); if (!t) return '';
            var heads = Array.prototype.slice.call(t.table.tHead ? t.table.tHead.rows[0].cells : []).map(function (c) { return c.textContent.replace(/\s+/g, ' ').trim(); });
            var rows = t.rows.filter(function (r) { return r.style.display !== 'none' && visible(r); });
            var onlyRow = rows.length === 1 ? rows[0] : null;
            if (!rows.length || (onlyRow && (onlyRow.cells.length === 1 || (onlyRow.cells[0] && onlyRow.cells[0].colSpan > 1)))) return 'The table is empty.';
            var text = 'The table has ' + rows.length + ' row' + (rows.length === 1 ? '' : 's') + (rows.length > limit ? '; here are the first ' + limit : '') + '. ';
            rows.slice(0, limit).forEach(function (r, i) {
                var cells = Array.prototype.slice.call(r.cells).map(function (c, k) {
                    var v = c.innerText.replace(/\s+/g, ' ').trim();
                    if (!v || /^actions?$/i.test(heads[k] || '')) return '';
                    return v;
                }).filter(Boolean);
                text += 'Row ' + (i + 1) + ': ' + cells.slice(0, 6).join(', ') + '. ';
            });
            return text;
        }
        // "what are the sales", "how many customers": reads the matching figure card on this page
        function askStat(q) {
            var words = q.split(' ').filter(function (w) { return w.length > 2 && w !== 'the' && w !== 'total'; });
            if (!words.length) return false;
            var stem = function (w) { return w.replace(/(?:ies|es|s)$/, ''); };
            var lines = statLines(), best = null;
            lines.forEach(function (ln) {
                var low = ln.toLowerCase(), hit = words.filter(function (w) { return low.indexOf(stem(w)) !== -1; }).length;
                if (hit === words.length && (!best || ln.length < best.length)) best = ln;
            });
            if (!best) return false;
            readAloud(best.replace(/GH\u00a2/g, 'GH\u00a2 '));
            return true;
        }
        // Reorders the rows already on screen (a paginated list only sorts the page you are looking at).
        var lastSort = null;
        function sortTable(colName, dir) {
            var t = tableRows(); if (!t || !t.table.tHead) { say('There is no table to sort on this page', 'warn'); return true; }
            var heads = Array.prototype.slice.call(t.table.tHead.rows[0].cells).map(function (c) { return c.textContent.replace(/\s+/g, ' ').trim(); });
            var target = normalize(colName).replace(/\b(?:column|the)\b/g, '').trim(), hits = [];
            heads.forEach(function (h, i) { var n = normalize(h); if (n && !/^actions?$/.test(n) && (n === target || n.indexOf(target) !== -1 || fuzzy(target, n) >= 0.8)) hits.push(i); });
            var exact = hits.filter(function (i) { return normalize(heads[i]) === target; });
            if (exact.length) hits = exact;
            if (!hits.length) { say('I could not find a \u201c' + colName + '\u201d column. Columns: ' + heads.filter(Boolean).join(', '), 'warn'); return true; }
            if (hits.length > 1) { say('Which column? ' + hits.map(function (i) { return heads[i]; }).join(' or '), 'warn'); return true; }
            var col = hits[0], body = t.table.tBodies[0];
            var data = t.rows.filter(function (r) { return r.cells.length > col && !(r.cells.length === 1 || r.cells[0].colSpan > 1); });
            if (data.length < 2) { say('Nothing to sort', 'warn'); return true; }
            var texts = data.map(function (r) { return r.cells[col].innerText.replace(/\s+/g, ' ').trim(); });
            var nums = texts.map(function (x) { var v = x.replace(/GH\u00a2|[$\u20ac\u00a3,%\s]/g, ''); return v !== '' && !isNaN(Number(v)) ? Number(v) : null; });
            var dates = texts.map(function (x) { return /[A-Za-z]/.test(x) || /[-\/]/.test(x) ? Date.parse(x) : NaN; });
            var kind = nums.every(function (n) { return n !== null; }) ? 'num' : dates.every(function (d) { return !isNaN(d); }) ? 'date' : 'text';
            if (!dir) dir = lastSort && lastSort.table === t.table && lastSort.col === col && lastSort.dir === 'asc' ? 'desc' : 'asc';
            var keyed = data.map(function (r, i) { return { r: r, k: kind === 'num' ? nums[i] : kind === 'date' ? dates[i] : texts[i].toLowerCase() }; });
            keyed.sort(function (a, b) {
                var d = kind === 'text' ? a.k.localeCompare(b.k, undefined, { numeric: true, sensitivity: 'base' }) : a.k - b.k;
                return dir === 'desc' ? -d : d;
            });
            var rest = t.rows.filter(function (r) { return data.indexOf(r) === -1; });
            keyed.forEach(function (x) { body.appendChild(x.r); });
            rest.forEach(function (r) { body.appendChild(r); });
            lastSort = { table: t.table, col: col, dir: dir };
            var word = kind === 'text' ? (dir === 'asc' ? 'A to Z' : 'Z to A') : kind === 'date' ? (dir === 'asc' ? 'oldest first' : 'newest first') : (dir === 'asc' ? 'lowest first' : 'highest first');
            say('Sorted by ' + heads[col] + ', ' + word + (document.querySelector('.pagination') ? ' (this page only)' : ''), 'ok');
            return true;
        }
        function readTable(n) {
            var s = tableSummary(n);
            if (!s) { say('There is no table on this page', 'warn'); return; }
            readAloud(s);
        }
        function readAloud(text) {
            say(text.length > 400 ? text.slice(0, 397) + '\u2026' : text, 'ok');
            if (canSpeak) speakLong(text, true);
        }
        function readPage(mode) {
            var text = headingText() ? headingText() + '. ' : '', sub = subtitleText();
            if (sub) text += sub + ' ';
            var stats = statLines();
            if (stats.length) text += 'Summary: ' + stats.join('. ') + '. ';
            if (mode !== 'stats') {
                var tbl = tableSummary(5); if (tbl) text += tbl;
                var fs = formFields(false);
                if (fs.length) text += 'The form has: ' + describeFields(fs) + '. ';
            }
            readAloud(text || 'There is nothing to read on this page.');
        }

        function doLogout() {
            var f = document.querySelector('.sidebar-logout-form');
            if (!f) { say('No log out button found', 'warn'); return; }
            askConfirm('logout', 'Log out?', 'You will need to sign in again.', function () { say('Logging out\u2026', 'ok'); f.submit(); });
        }

        // ----- Till (POS screen only) -----
        var pending = null, pendingTimer = null;
        function tillAvailable() { return !!(document.getElementById('completeSaleBtn') && document.getElementById('productGrid')); }
        // Business-defined nicknames: [{id, name, aliases}] for ALL products (the grid only shows a page).
        var VOICE_ALIASES = (function () {
            try { var el = document.getElementById('posVoiceAliases'); return el ? JSON.parse(el.textContent) || [] : []; } catch (e) { return []; }
        })();
        function aliasesFor(id, name) {
            var out = [], n = normalize(name);
            VOICE_ALIASES.forEach(function (a) { if (String(a.id) === String(id) || normalize(a.name) === n) out = out.concat(a.aliases); });
            return out;
        }
        function productItems() {
            return Array.prototype.map.call(document.querySelectorAll('.product-item[data-product-id]'), function (el) {
                var id = el.getAttribute('data-product-id'), name = el.getAttribute('data-name') || '';
                return { id: id, name: name, aliases: aliasesFor(id, name), el: el };
            });
        }
        function cartItems() {
            return Array.prototype.map.call(document.querySelectorAll('#cartItems .cart-item'), function (el) {
                var b = el.querySelector('.cart-remove-btn'), label = b ? (b.getAttribute('aria-label') || '') : '';
                var nm = label.replace(/^Remove\s+/i, '').replace(/\s+from cart$/i, '');
                return { id: el.getAttribute('data-cart-index'), name: nm, aliases: aliasesFor(null, nm), btn: b };
            });
        }
        function grandTotal() { var el = document.getElementById('receiptGrandTotal'); return el ? el.textContent.trim() : ''; }
        function activePayment() { var a = document.querySelector('.pay-method-pill.active'); return a ? a.getAttribute('data-method') : ''; }

        function clearPending() {
            clearTimeout(pendingTimer); pending = null;
            var d = document.getElementById('voiceNavConfirm'); if (d) d.remove();
        }
        function askConfirm(kind, title, detail, run) {
            clearPending();
            var box = document.createElement('div');
            box.id = 'voiceNavConfirm'; box.className = 'voice-nav-help'; box.setAttribute('role', 'alertdialog'); box.setAttribute('aria-label', title);
            var h = document.createElement('h2'); h.textContent = title; box.appendChild(h);
            var p = document.createElement('p'); p.textContent = detail + ' Say \u201cconfirm\u201d or \u201ccancel\u201d (or use the buttons).'; box.appendChild(p);
            var yes = document.createElement('button'); yes.type = 'button'; yes.textContent = 'Confirm';
            var no = document.createElement('button'); no.type = 'button'; no.textContent = 'Cancel'; no.className = 'secondary';
            yes.addEventListener('click', function () { var r = run; clearPending(); r(); });
            no.addEventListener('click', function () { clearPending(); say('Cancelled'); });
            box.appendChild(yes); box.appendChild(no); document.body.appendChild(box);
            no.focus({ preventScroll: true });   // Enter/Space must never confirm by accident
            speakOut(title + ' ' + detail + ' Say confirm or cancel.');
            pending = { kind: kind, run: run };
            pendingTimer = setTimeout(function () { clearPending(); say('Timed out \u2014 cancelled', 'warn'); }, 15000);
        }

        function openCheckoutPanel() {
            if (window.POS && typeof window.POS.openCheckout === 'function') { try { window.POS.openCheckout(); } catch (e) {} }
        }
        function readyToSubmit(label) {
            if (!cartItems().length) { say('The cart is empty', 'warn'); return false; }
            if (!activePayment()) { say('Choose a payment method first, e.g. \u201cpay with cash\u201d', 'warn'); openCheckoutPanel(); return false; }
            return true;
        }

        // returns true when the utterance was handled as a till command
        function runTill(t, heard) {
            if (t.action === 'confirm' || t.action === 'cancel') {
                if (!pending) { return false; }           // nothing to confirm: fall through to normal handling
                if (t.action === 'cancel') { clearPending(); say('Cancelled'); return true; }
                var r = pending.run; clearPending(); r(); return true;
            }
            if (pending) { clearPending(); say('Cancelled', 'warn'); return true; }  // any other speech cancels
            if (!tillAvailable()) {
                if (t.action === 'add' || t.action === 'addmany' || t.action === 'setqty' || t.action === 'remove' || t.action === 'customer') return false;   // may be a navigation phrase ("add product", "customer")
                say('Till commands only work on the sales screen', 'warn'); return true;
            }
            switch (t.action) {
                case 'total': say('Total: ' + (grandTotal() || '0.00') + ' (' + cartItems().length + ' line' + (cartItems().length === 1 ? '' : 's') + ')', 'ok'); return true;
                case 'pay':
                    var pill = document.querySelector('.pay-method-pill[data-method="' + t.method + '"]');
                    if (!pill) { say(t.method + ' is not available', 'warn'); return true; }
                    pill.click(); say('Payment: ' + t.method, 'ok'); return true;
                case 'addmany': {
                    var done = [], missed = [];
                    t.items.forEach(function (it) {
                        var r = matchProduct(it.name, productItems()), c = r.status === 'match' && r.item.el.querySelector('.enterprise-product-card');
                        if (!c) { missed.push(it.name); return; }
                        for (var k = 0; k < it.qty; k++) c.click();
                        done.push(it.qty + ' \u00d7 ' + r.item.name);
                    });
                    if (!done.length) return false;
                    say('Added ' + done.join(', ') + (missed.length ? '. Could not find ' + missed.join(', ') : ''), missed.length ? 'warn' : 'ok');
                    return true;
                }
                case 'add': {
                    var res = matchProduct(t.name, productItems());
                    if (res.status === 'ambiguous') { say('Which one? ' + res.options.join(', ') + '. Say the full name.', 'warn'); return true; }
                    if (res.status !== 'match') {
                        // a nickname may belong to a product that is not on this page of the grid
                        var far = VOICE_ALIASES.length ? matchProduct(t.name, VOICE_ALIASES) : { status: 'none' };
                        if (far.status !== 'match') return false;   // let navigation try; its fallback reports "not found"
                        var more = document.getElementById('loadMoreBtn');
                        if (!more) return false;
                        say('Finding ' + far.item.name + '\u2026');
                        // The grid shows one page at a time: keep loading pages until the product appears.
                        var tries = 0, want = far.item, qty = t.qty;
                        var timer = setInterval(function () {
                            var hit = document.querySelector('.product-item[data-product-id="' + want.id + '"] .enterprise-product-card');
                            if (hit) {
                                clearInterval(timer);
                                for (var q = 0; q < qty; q++) hit.click();
                                say('Added ' + qty + ' \u00d7 ' + want.name, 'ok');
                                return;
                            }
                            var btn = document.getElementById('loadMoreBtn');
                            if (btn && !btn.disabled) btn.click();
                            else if (!btn || ++tries > 120) { clearInterval(timer); say('Could not find ' + want.name + ' on the screen', 'warn'); }
                        }, 150);
                        return true;
                    }
                    var card = res.item.el.querySelector('.enterprise-product-card');
                    if (!card) { say('Cannot add ' + res.item.name, 'warn'); return true; }
                    for (var i = 0; i < t.qty; i++) card.click();
                    say('Added ' + t.qty + ' \u00d7 ' + res.item.name, 'ok'); return true;
                }
                case 'undo': {
                    var ub = document.querySelector('#toastStack [data-action=undoDelete]');
                    if (!ub) { say('There is nothing to undo. Undo works for a few seconds after removing an item.', 'warn'); return true; }
                    ub.click(); say('Put it back', 'ok'); return true;
                }
                case 'setqty': {
                    var lines = cartItems();
                    if (!lines.length) { say('The cart is empty', 'warn'); return true; }
                    var line;
                    if (!t.name) line = lines[lines.length - 1];
                    else {
                        var sq = matchProduct(t.name, lines);
                        if (sq.status === 'ambiguous') { say('Which one? ' + sq.options.join(', '), 'warn'); return true; }
                        if (sq.status !== 'match') { say('\u201c' + t.name + '\u201d is not in the cart', 'warn'); return true; }
                        line = sq.item;
                    }
                    if (t.qty < 1) { say('Say \u201cremove ' + line.name + '\u201d to take it out', 'warn'); return true; }
                    var want = Math.min(t.qty, MAX_QTY), idx = line.id, guard = 0, cur;
                    function qtyOf() { var r = document.querySelector('#cartItems .cart-item[data-cart-index="' + idx + '"]'); var q = r && r.querySelector('.qty-value'); return { row: r, n: q ? parseInt(q.textContent, 10) : NaN }; }
                    while (guard++ < 400) {
                        cur = qtyOf();
                        if (!cur.row || isNaN(cur.n) || cur.n === want) break;
                        var b = cur.row.querySelector(cur.n < want ? '[data-action=increaseQty]' : '[data-action=decreaseQty]');
                        if (!b) break;
                        b.click();
                        var after = qtyOf();
                        if (after.n === cur.n) break;                 // stock limit reached
                    }
                    cur = qtyOf();
                    if (cur.n === want) say(line.name + ': ' + want, 'ok');
                    else say(line.name + ' is now ' + cur.n + (cur.n < want ? ' (that is all the stock there is)' : ''), cur.n < want ? 'warn' : 'ok');
                    return true;
                }
                case 'remove': {
                    var rm = matchProduct(t.name, cartItems());
                    if (rm.status === 'ambiguous') { say('Which one? ' + rm.options.join(', '), 'warn'); return true; }
                    if (rm.status !== 'match' || !rm.item.btn) { say('\u201c' + t.name + '\u201d is not in the cart', 'warn'); return true; }
                    rm.item.btn.click(); say('Removed ' + rm.item.name + ' (undo is shown on screen)', 'ok'); return true;
                }
                case 'clear':
                    if (!cartItems().length) { say('The cart is already empty', 'warn'); return true; }
                    askConfirm('clear', 'Clear the whole cart?', cartItems().length + ' item line(s) will be removed.', function () {
                        var guard = 0, items;
                        while ((items = cartItems()).length && guard++ < 200) items[0].btn.click();
                        say('Cart cleared', 'ok');
                    });
                    return true;
                case 'tax':
                case 'discount': {
                    var row = document.querySelectorAll(t.action === 'tax' ? '#taxPillRow .td-pill' : '#discountPillRow .td-pill');
                    var pills = Array.prototype.map.call(row, function (el) { return { id: el.textContent.trim(), name: el.textContent.trim(), el: el }; });
                    var want = t.name === 'none' ? 'none' : t.name;
                    var found = matchProduct(want, pills);
                    if (found.status === 'ambiguous') { say('Which one? ' + found.options.join(', '), 'warn'); return true; }
                    if (found.status !== 'match') { say('No ' + t.action + ' called \u201c' + t.name + '\u201d. Options: ' + pills.map(function (x) { return x.name; }).join(', '), 'warn'); return true; }
                    found.item.el.click(); say(t.action[0].toUpperCase() + t.action.slice(1) + ': ' + found.item.name + ' \u2014 total ' + grandTotal(), 'ok'); return true;
                }
                case 'exact': {
                    if (!activePayment()) { say('Choose a payment method first, e.g. \u201cpay with cash\u201d', 'warn'); return true; }
                    var q = Array.prototype.filter.call(document.querySelectorAll('.quick-cash-btn'), function (b) { return /exact/i.test(b.textContent); })[0];
                    if (!q) { say('Exact amount is only offered for cash', 'warn'); return true; }
                    q.click(); say('Amount paid set to the exact total', 'ok'); return true;
                }
                case 'amount': {
                    var inp = document.getElementById('amountPaid');
                    if (!inp) { say('No amount field available', 'warn'); return true; }
                    inp.value = String(t.amount); inp.dispatchEvent(new Event('input', { bubbles: true }));
                    say('Amount paid: ' + t.amount, 'ok'); return true;
                }
                case 'customer': {
                    var cb = document.getElementById('openCustomerBtn');
                    if (!cb) return false;
                    cb.click(); say('Choose a customer on screen', 'ok'); return true;
                }
                case 'scan':
                    if (window.POS && typeof window.POS.handleBarcodeScan === 'function') { window.POS.handleBarcodeScan(t.code); say('Scanning ' + t.code, 'ok'); }
                    else say('Barcode lookup is not available here', 'warn');
                    return true;
                case 'complete':
                    if (!readyToSubmit()) return true;
                    openCheckoutPanel();
                    askConfirm('complete', 'Complete this sale?', 'Total ' + grandTotal() + ', paid by ' + activePayment() + '.', function () {
                        var b = document.getElementById('completeSaleBtn'); if (b) b.click();
                    });
                    return true;
                case 'proforma':
                    if (!readyToSubmit()) return true;
                    openCheckoutPanel();
                    askConfirm('proforma', 'Create a pro forma invoice?', 'Total ' + grandTotal() + '. Stock is not deducted until it becomes a sale.', function () {
                        var b = document.getElementById('proformaBtn'); if (b) b.click();
                    });
                    return true;
            }
            return false;
        }


        function runPageControl(c) {
            switch (c.action) {
                case 'page': {
                    // Pages use different pagination markup, so look at any link that carries ?page=N.
                    var links = Array.prototype.slice.call(document.querySelectorAll('a[href*="page="]')).filter(function (a) { return a.offsetParent !== null; });
                    function kind(a, word, icons) {
                        var label = ((a.getAttribute('aria-label') || '') + ' ' + (a.getAttribute('title') || '') + ' ' + (a.getAttribute('rel') || '') + ' ' + a.textContent).toLowerCase();
                        return label.indexOf(word) !== -1 || !!a.querySelector(icons);
                    }
                    var target = null;
                    if (c.arg === 'next') target = links.filter(function (a) { return kind(a, 'next', '.fa-chevron-right,.fa-angle-right,.fa-angle-double-right') || /[\u203a\u00bb>]/.test(a.textContent); })[0];
                    else if (c.arg === 'prev') target = links.filter(function (a) { return kind(a, 'prev', '.fa-chevron-left,.fa-angle-left,.fa-angle-double-left') || /[\u2039\u00ab<]/.test(a.textContent); })[0];
                    else target = links.filter(function (a) { return a.textContent.trim() === c.arg; })[0];
                    if (!target) { say(c.arg === 'next' ? 'This is the last page (or there is no pagination)' : c.arg === 'prev' ? 'This is the first page (or there is no pagination)' : 'Page ' + c.arg + ' is not available', 'warn'); return true; }
                    say('Opening page\u2026', 'ok'); window.location.assign(target.href); return true;
                }
                case 'export': {
                    var cands = Array.prototype.slice.call(document.querySelectorAll('a[href], button')).filter(function (el) {
                        return el.offsetParent !== null && /export|download/i.test(el.textContent + ' ' + (el.getAttribute('onclick') || '')) && !/delete|remove|refund/i.test(el.textContent);
                    });
                    var pick = cands.filter(function (el) { return new RegExp(c.arg, 'i').test(el.textContent + ' ' + (el.getAttribute('href') || '') + ' ' + (el.getAttribute('onclick') || '')); })[0] || null;
                    if (!pick) { say('No ' + c.arg.toUpperCase() + ' export on this page', 'warn'); return true; }
                    say('Exporting ' + c.arg.toUpperCase() + '\u2026', 'ok'); pick.click(); return true;
                }
                case 'theme': {
                    var tg = document.getElementById('themeToggle');
                    if (!tg) { say('No theme switch on this page', 'warn'); return true; }
                    var dark = document.documentElement.classList.contains('dark-mode') || document.body.classList.contains('dark-mode');
                    if ((c.arg === 'dark' && dark) || (c.arg === 'light' && !dark)) { say('Already in ' + c.arg + ' mode'); return true; }
                    tg.click(); say('Switched theme', 'ok'); return true;
                }
                case 'menu': {
                    var sb = document.getElementById('sidebarToggle');
                    if (!sb) { say('No menu button on this page', 'warn'); return true; }
                    sb.click(); say('Menu toggled', 'ok'); return true;
                }
                case 'fullscreen': {
                    var fb = document.getElementById('fullscreenBtn');
                    if (!fb) { say('Full screen is not available here', 'warn'); return true; }
                    fb.click(); return true;
                }
                case 'stock':
                    if (typeof window.loadStockModal === 'function') { window.loadStockModal(c.arg); say(c.arg === 'low' ? 'Showing low-stock products' : 'Showing out-of-stock products', 'ok'); }
                    else say('Say \u201cgo to dashboard\u201d first \u2014 stock alerts are on the dashboard', 'warn');
                    return true;
                case 'ask': {
                    var ci = document.getElementById('chatInput'), sbtn = document.getElementById('sendBtn');
                    if (!ci || !sbtn) { say('The AI assistant is on the dashboard. Say \u201cgo to dashboard\u201d.', 'warn'); return true; }
                    ci.value = c.arg; ci.dispatchEvent(new Event('input', { bubbles: true }));
                    sbtn.click(); say('Asking: ' + c.arg, 'ok'); return true;
                }
            }
            return false;
        }

        // Tries one transcript. Returns true when it was understood and acted on; otherwise a
        // {msg, kind, rank} describing why not (nothing has been changed in that case).
        function interpret(heard) {
            var till = parseTill(heard);
            if (till && runTill(till, heard)) return true;
            var util = parseUtility(heard);
            if (util) { clearPending(); runUtility(util); return true; }
            var ctl = parsePageControl(heard);
            if (ctl && runPageControl(ctl)) { clearPending(); return true; }
            var inter = parseInteract(heard), softFail = null;
            if (inter && !inter.soft) {
                clearPending();                        // (a command that asks for confirmation sets its own)
                var ir = runInteract(inter);
                if (ir === true) return true;
                if (ir && ir.msg) softFail = ir;
            }
            var res = matchNavigation(heard, commands);
            if (res.status === 'match') {
                clearPending();
                if (res.command.url === location.pathname) { say('You are already on ' + res.command.label); return true; }
                say('Opening ' + res.command.label + '\u2026', 'ok');
                window.location.assign(res.command.url);
                return true;
            }
            if (inter && inter.soft) {              // "open <something on the page>" once navigation found nothing
                clearPending();
                var sr = runInteract(inter);
                if (sr === true) return true;
                if (sr && sr.msg) softFail = sr;
            }
            if (softFail) return softFail;
            if (res.status === 'ambiguous') return { msg: 'Did you mean: ' + res.options.join(' or ') + '?', kind: 'warn', rank: 2 };
            if (till && till.action === 'add' && tillAvailable()) {
                return { msg: 'No product matching \u201c' + till.name + '\u201d on screen. Try \u201csearch for ' + till.name + '\u201d.', kind: 'warn', rank: 3 };
            }
            var near = closestNavigation(heard, commands);
            if (near && near.command.url !== location.pathname) {
                askConfirm('suggest', 'Did you mean \u201c' + near.command.label + '\u201d?', 'I heard \u201c' + heard + '\u201d.', function () {
                    say('Opening ' + near.command.label + '\u2026', 'ok'); window.location.assign(near.command.url);
                });
                return true;
            }
            return { msg: 'Didn\u2019t catch a command: \u201c' + heard + '\u201d. Say \u201chelp\u201d.', kind: 'warn', rank: 1 };
        }

        // alternatives: the engine's best guesses for what was said (best first)
        // A clear page/utility command that has stopped changing for a moment runs right away instead of
        // waiting for the speech service's slower end-of-speech signal. Anything that fills values, edits the
        // till or changes data still waits for the final transcript.
        var earlyTimer = null, earlyFired = -1, earlyAt = 0;
        function earlyRecent() { return earlyFired !== -1 && Date.now() - earlyAt < 6000; }
        // Till commands that run early (after how many ms of the transcript standing still), or 0 = wait for the final text.
        // Only complete phrases that cannot be extended into something different, and that "undo" can reverse:
        // payment method, exact amount, undo, and "add <exact product name>" when no other product name begins with it.
        function earlyTillDelay(t) {
            if (t.action === 'pay' || t.action === 'exact' || t.action === 'undo') return 450;
            if (t.action === 'add' && tillAvailable()) {
                var items = productItems(), want = normalize(t.name).replace(/^(?:the|a|an)\s+/, ''), hits = 0;
                if (!want) return 0;
                for (var i = 0; i < items.length; i++) {
                    var names = [normalize(items[i].name)].concat((items[i].aliases || []).map(normalize)).filter(Boolean);
                    for (var j = 0; j < names.length; j++) {
                        if (names[j] !== want && names[j].indexOf(want + ' ') === 0) return 0;      // "milk" could still become "milk chocolate"
                        if (names[j] === want) hits++;
                    }
                }
                return hits === 1 ? 800 : 0;
            }
            return 0;
        }
        function earlyDelay(text) {
            var c = candidates([text]);
            for (var i = 0; i < c.length; i++) {
                var till = parseTill(c[i]);
                if (till) return earlyTillDelay(till);
                if (parsePageControl(c[i])) return 0;
                if (parseUtility(c[i]) || (parseInteract(c[i]) && !parseInteract(c[i]).soft) || matchNavigation(c[i], commands).status === 'match') return earlySafe(text) ? 450 : 0;
            }
            return 0;
        }
        function earlySafe(text) {
            var c = candidates([text]);
            for (var i = 0; i < c.length; i++) {
                if (parseTill(c[i]) || parsePageControl(c[i])) return false;
                var u = parseUtility(c[i]);
                if (u) return ['hush', 'describe', 'readpage', 'typebox', 'speechmode', 'cartview'].indexOf(u.action) !== -1;
                var it = parseInteract(c[i]);
                if (it && !it.soft) return false;
                if (matchNavigation(c[i], commands).status === 'match') return true;
            }
            return false;
        }
        function armEarly(text, index) {
            clearTimeout(earlyTimer);
            var delay = (earlyRecent() && earlyFired === index) ? 0 : earlyDelay(text);
            if (!delay) return;
            earlyTimer = setTimeout(function () {
                if (listenBlocked()) return;
                earlyFired = index; earlyAt = Date.now(); handle([text]);
            }, delay);
        }
        function handle(alternatives) {
            try { document.dispatchEvent(new Event('app:activity')); } catch (e) { /* keeps the idle timer from running out while someone talks to the app */ }
            var tries = candidates(alternatives), worst = null;
            for (var k = 0; k < tries.length; k++) {
                var r = interpret(tries[k]);
                if (r === true) return;
                if (!worst || r.rank > worst.rank) worst = r;
            }
            if (worst) say(worst.msg, worst.kind);
        }

        // ----- Bundled offline engine (Vosk, WebAssembly): same interface as SpeechRecognition -----
        var voskModelPromise = null;
        function loadVoskScript() {
            return new Promise(function (resolve, reject) {
                if (window.Vosk) return resolve();
                window.VOSK_WORKER_URL = offline.worker;
                var el = document.createElement('script');
                el.src = offline.engine; el.onload = function () { window.Vosk ? resolve() : reject(new Error('engine did not start')); };
                el.onerror = function () { reject(new Error('engine file missing')); };
                document.head.appendChild(el);
            });
        }
        function getVoskModel(status) {
            if (!voskModelPromise) {
                status('Loading offline speech\u2026 (a few seconds)', 'ok');
                // Check the model file exists first (the engine itself never reports a 404), and give up after 3 minutes.
                var check = fetch(offline.model, { method: 'HEAD', credentials: 'same-origin' }).then(function (r) {
                    if (!r.ok) throw new Error('speech model file not found (run manage.py install_offline_speech)');
                });
                var timeout = new Promise(function (_, reject) { setTimeout(function () { reject(new Error('timed out loading the speech model')); }, 180000); });
                voskModelPromise = Promise.race([check.then(loadVoskScript).then(function () { return window.Vosk.createModel(offline.model); }), timeout])
                    .then(function (m) { status('Offline speech ready', 'ok'); return m; })
                    .catch(function (e) { voskModelPromise = null; throw e; });
            }
            return voskModelPromise;
        }
        function VoskShim() { this.onstart = this.onresult = this.onerror = this.onend = this.onstatus = null; this.running = false; this.token = null; this.parts = null; }
        VoskShim.prototype.start = function () {
            var self = this, token = {};
            if (self.running) throw new Error('already started');
            self.running = true; self.token = token;
            getVoskModel(function (m, k) { if (self.onstatus) self.onstatus(m, k); }).then(function (model) {
                if (self.token !== token) return null;
                return navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 } }).then(function (stream) {
                    if (self.token !== token) { stream.getTracks().forEach(function (t) { t.stop(); }); return; }
                    var ctx = new AudioCtx(), recog = new model.KaldiRecognizer(ctx.sampleRate);
                    recog.on('result', function (msg) {
                        var text = ((msg && msg.result && msg.result.text) || '').trim();
                        if (!text || !self.onresult) return;
                        var alt = [{ transcript: text, confidence: 1 }]; alt.isFinal = true;
                        self.onresult({ resultIndex: 0, results: [alt] });
                    });
                    var node = ctx.createScriptProcessor(4096, 1, 1);
                    node.onaudioprocess = function (ev) { try { recog.acceptWaveform(ev.inputBuffer); } catch (err) { /* keep listening */ } };
                    var src = ctx.createMediaStreamSource(stream);
                    src.connect(node); node.connect(ctx.destination);
                    self.parts = { stream: stream, ctx: ctx, node: node, src: src, recog: recog };
                    if (self.onstart) self.onstart();
                });
            }).catch(function (err) {
                if (self.token !== token) return;
                self.running = false; self.teardown();
                var name = err && err.name;
                if (self.onerror) self.onerror({ error: name === 'NotAllowedError' ? 'not-allowed' : name === 'NotFoundError' ? 'audio-capture' : 'offline-engine', message: err && err.message });
                if (self.onend) self.onend();
            });
        };
        VoskShim.prototype.teardown = function () {
            var p = this.parts; this.parts = null; if (!p) return;
            try { p.node.onaudioprocess = null; p.src.disconnect(); p.node.disconnect(); } catch (e) {}
            try { p.recog.remove(); } catch (e) {}
            try { p.stream.getTracks().forEach(function (t) { t.stop(); }); } catch (e) {}
            try { p.ctx.close(); } catch (e) {}
        };
        VoskShim.prototype.stop = function () {
            var was = this.running; this.running = false; this.token = null; this.teardown();
            if (was && this.onend) this.onend();
        };
        VoskShim.prototype.abort = function () { this.running = false; this.token = null; this.teardown(); };

        var recKind = null;
        function dropRec() { if (rec) { rec.onend = null; try { rec.abort(); } catch (e) {} rec = null; listening = false; } }
        function build(kind) {
            recKind = kind;
            rec = kind === 'vosk' ? new VoskShim() : new Rec();
            if (kind === 'vosk') rec.onstatus = function (m, k) { say(m, k || 'ok'); };
            rec.lang = data.lang || navigator.language || 'en-US';
            rec.continuous = true; rec.interimResults = kind !== 'vosk'; rec.maxAlternatives = 3;
            rec.onstart = function () { listening = true; earlyFired = -1; setUI(true); say('Listening…', 'ok'); };   // a new session numbers its results from 0 again
            rec.onresult = function (e) {
                if (listenBlocked()) {                 // the microphone can hear the speaker: ignore, except an explicit "stop"
                    for (var j = e.resultIndex; j < e.results.length; j++) {
                        var said = e.results[j][0].transcript;
                        if (speaking && parseUtility(normalize(said)) && parseUtility(normalize(said)).action === 'hush') { hush(); say('Stopped reading'); return; }
                    }
                    return;
                }
                for (var i = e.resultIndex; i < e.results.length; i++) {
                    if (isEcho(e.results[i][0].transcript)) { clearTimeout(earlyTimer); continue; }     // our own voice
                    if (!e.results[i].isFinal) {
                        var partial = e.results[i][0].transcript;
                        hearing(partial); armEarly(partial, i);
                        continue;
                    }
                    clearTimeout(earlyTimer);
                    if (earlyRecent() && earlyFired === i) { earlyFired = -1; continue; }     // already ran from the settled partial
                    earlyFired = -1;
                    var alts = [];
                    for (var k = 0; k < e.results[i].length && k < 3; k++) alts.push(e.results[i][k].transcript);
                    handle(alts);
                }
            };
            rec.onerror = function (e) {
                if (e.error === 'not-allowed' || e.error === 'service-not-allowed') {
                    wantOn = false; store(false, KEY_ON, null);
                    say('Microphone permission was denied. Allow it in the browser address bar to use voice control.', 'warn', true);
                } else if (e.error === 'audio-capture') { wantOn = false; say('No microphone found.', 'warn'); }
                else if (e.error === 'offline-engine') {
                    stop(true); say('Offline speech couldn\u2019t start (' + (e.message || 'engine error') + '). Use the command box (Alt+Shift+K).', 'warn', true); showTypeBox();
                }
                else if (e.error === 'network') {
                    if ((localSupported() || canVosk) && !forceLocalOnce) { forceLocalOnce = true; forcedAt = Date.now(); say('Speech service unreachable \u2014 trying on-device speech\u2026', 'warn'); stop(false); setTimeout(start, 300); }
                    else if (!localSupported() && !canVosk) { stop(true); say(noOfflineMsg(), 'warn', true); showTypeBox(); }
                }
            };
            rec.onend = function () {
                listening = false; setUI(false);
                if (wantOn) { clearTimeout(restartTimer); restartTimer = setTimeout(function () {
                        // a past connection hiccup must not keep us on the slower offline engine for good
                        if (forceLocalOnce && navigator.onLine !== false && Date.now() - forcedAt > 60000) { forceLocalOnce = false; start(); return; }
                        try { rec.start(); } catch (e) {}
                    }, 60); }
            };
        }

        // ----- Typed commands: the same interpreter, no speech service needed (works fully offline) -----
        function showTypeBox() {
            var old = document.getElementById('voiceNavType');
            if (old) { old.querySelector('input').focus(); return; }
            var box = document.createElement('form');
            box.id = 'voiceNavType'; box.className = 'voice-nav-type'; box.setAttribute('role', 'search'); box.setAttribute('aria-label', 'Type a command');
            var input = document.createElement('input');
            input.type = 'text'; input.autocomplete = 'off'; input.setAttribute('aria-label', 'Command'); input.placeholder = 'Type a command, e.g. \u201cgo to customers\u201d or \u201cwhat is this page\u201d';
            var go = document.createElement('button'); go.type = 'submit'; go.textContent = 'Run';
            var x = document.createElement('button'); x.type = 'button'; x.textContent = '\u00d7'; x.className = 'secondary'; x.setAttribute('aria-label', 'Close command box');
            box.appendChild(input); box.appendChild(go); box.appendChild(x);
            box.addEventListener('submit', function (e) { e.preventDefault(); var v = input.value.trim(); if (v) { input.value = ''; handle([v]); } });
            x.addEventListener('click', function () { box.remove(); });
            input.addEventListener('keydown', function (e) { if (e.key === 'Escape') box.remove(); e.stopPropagation(); });
            document.body.appendChild(box); input.focus();
        }

        // ----- Offline speech: on-device recognition where the browser has it (Chrome/Edge 139+) -----
        var localActive = false;
        function localSupported() { return !!(Rec && typeof Rec.available === 'function' && 'processLocally' in Rec.prototype); }
        function wantLocal() { var pref = store(true, KEY_LOCAL); return pref === '1' || (pref !== '0' && navigator.onLine === false); }
        function chromeMajor() { var m = /(?:Chrome|Edg|CriOS)\/(\d+)/.exec(navigator.userAgent || ''); return m ? parseInt(m[1], 10) : 0; }
        function noOfflineMsg() {
            var v = chromeMajor();
            return 'This browser can\u2019t recognise speech without the internet' + (v && v < 139 ? ' (Chrome/Edge ' + v + '; on-device speech needs 139 or newer)' : '') + '. Ask your administrator to install the offline speech model (manage.py install_offline_speech), or use the command box (Alt+Shift+K).';
        }
        // cb('cloud' | 'local' | 'vosk' | 'none'): which recogniser to start ('none' = don't start; the reason was shown).
        function prepareSpeechMode(cb) {
            var lang = data.lang || navigator.language || 'en-US';
            var local = wantLocal() || forceLocalOnce, online = navigator.onLine !== false;
            function fallback(reasonMsg) {                  // on-device unavailable: bundled engine, else explain
                if (canVosk) return cb('vosk');
                say(reasonMsg, 'warn', true); showTypeBox(); cb('none');
            }
            if (!Rec) return cb(canVosk ? 'vosk' : 'none');
            // Fast path: the last start on this browser was cloud speech and nothing says otherwise, so skip the
            // asynchronous availability check (it delays the microphone after every page change).
            if (!local && online && store(true, KEY_LASTMODE) === 'cloud') return cb('cloud');
            if (!localSupported()) {
                if (!local) return cb('cloud');
                return fallback(noOfflineMsg());
            }
            Promise.resolve(Rec.available({ langs: [lang], processLocally: true })).then(function (state) {
                if (state === 'available') return cb(local ? 'local' : 'cloud');   // online: cloud is more accurate; the pack is ready when the internet drops
                var installable = (state === 'downloadable' || state === 'downloading') && typeof Rec.install === 'function';
                if (installable && online) {
                    // One-time pack download, in the background while online so it is ready before the internet drops.
                    say('Downloading the offline speech pack (one time)\u2026', 'ok');
                    var done = Promise.resolve(Rec.install({ langs: [lang], processLocally: true })).then(function (ok) {
                        if (ok) say('Offline speech is ready \u2014 voice control now works without internet', 'ok');
                        return ok;
                    }).catch(function () { return false; });
                    if (!local) return cb('cloud');
                    return done.then(function (ok) { if (ok) return cb('local'); fallback('Couldn\u2019t install offline speech. Use the command box (Alt+Shift+K).'); });
                }
                if (!local) return cb('cloud');
                fallback(installable ? 'The offline speech pack isn\u2019t installed yet and there is no internet to download it. Connect once (voice control downloads it automatically) \u2014 until then use the command box (Alt+Shift+K).' : 'Offline speech isn\u2019t available for this language in this browser. Use the command box (Alt+Shift+K).');
            }).catch(function () {
                if (!local) return cb('cloud');
                fallback('Offline speech check failed. Use the command box (Alt+Shift+K).');
            });
        }
        var forceLocalOnce = false, forcedAt = 0;
        function setSpeechMode(mode) {
            if (mode === 'status') {
                say((engineMode === 'vosk' ? 'Using the bundled offline speech engine' : localActive ? 'Using on-device speech (works offline)' : 'Using the cloud speech service') + (navigator.onLine === false ? '; you are offline' : '; you are online'), 'ok'); return;
            }
            if (!hasRec) { say('This browser has no speech recognition. Use the command box.', 'warn'); showTypeBox(); return; }
            store(false, KEY_LOCAL, mode === 'local' ? '1' : '0');
            say(mode === 'local' ? 'Switching to on-device speech' : 'Switching to the cloud speech service', 'ok');
            if (wantOn) { stop(false); setTimeout(start, 500); }
        }

        var engineMode = 'cloud';
        function start() {
            if (!hasRec) { showTypeBox(); return; }
            wantOn = true; store(false, KEY_ON, '1');
            prepareSpeechMode(function (mode) {
                if (mode === 'none') { wantOn = false; setUI(false); return; }
                var kind = mode === 'vosk' ? 'vosk' : 'native';
                if (!rec || recKind !== kind) { dropRec(); build(kind); }
                if (kind === 'native') { try { if ('processLocally' in rec) rec.processLocally = mode === 'local'; } catch (e) {} }
                engineMode = mode; localActive = mode === 'local' || mode === 'vosk';
                store(false, KEY_LASTMODE, mode === 'cloud' ? 'cloud' : null);
                if (wantOn) { try { rec.start(); } catch (e) { /* already started */ } }
            });
        }
        function stop(remember) {
            wantOn = false; if (remember) store(false, KEY_ON, null);
            clearTimeout(restartTimer);
            if (rec) { try { rec.stop(); } catch (e) {} }
            setUI(false);
        }

        function askConsent(then) {
            var box = document.createElement('div');
            box.className = 'voice-nav-help'; box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', 'Enable voice control');
            box.innerHTML = '<h2>Enable voice control?</h2>' +
                '<p>Your browser will ask for microphone access. Speech is transcribed by your browser\u2019s speech service ' +
                '(in Chrome and Edge, audio is sent to that vendor to be converted to text). This app never receives or stores audio. ' +
                'Voice control only listens while the microphone button is on. If an offline speech model is installed, the app can also recognise speech entirely inside your browser with no internet.</p>';
            var yes = document.createElement('button'); yes.type = 'button'; yes.textContent = 'Enable';
            var no = document.createElement('button'); no.type = 'button'; no.textContent = 'Not now'; no.className = 'secondary';
            yes.addEventListener('click', function () { store(false, KEY_CONSENT, '1'); box.remove(); then(); });
            no.addEventListener('click', function () { box.remove(); });
            box.appendChild(yes); box.appendChild(no); document.body.appendChild(box); yes.focus({ preventScroll: true });
        }

        function toggle() {
            if (!hasRec) { showTypeBox(); return; }
            if (wantOn) { stop(true); say('Voice control off'); return; }
            if (store(true, KEY_CONSENT) === '1') start(); else askConsent(start);
        }
        btn.addEventListener('click', toggle);
        document.addEventListener('keydown', function (e) {
            if (e.altKey && e.shiftKey && (e.key === 'V' || e.key === 'v')) { e.preventDefault(); toggle(); }
            if (e.altKey && e.shiftKey && (e.key === 'K' || e.key === 'k')) { e.preventDefault(); showTypeBox(); }
            if (e.key === 'Escape') { var h = document.getElementById('voiceNavHelp'); if (h) h.remove(); }
        });
        // Connection changes while listening: re-pick cloud or on-device speech.
        window.addEventListener('offline', function () { if (wantOn && hasRec) { say('You are offline \u2014 switching speech mode', 'warn'); forceLocalOnce = false; stop(false); setTimeout(start, 500); } });
        window.addEventListener('online', function () { forceLocalOnce = false; if (wantOn && hasRec && localActive && store(true, KEY_LOCAL) === null) { say('Back online', 'ok'); stop(false); setTimeout(start, 500); } });
        window.addEventListener('pagehide', function () { if (rec) { try { rec.abort(); } catch (e) {} } });

        // Resume after a voice-triggered navigation (consent + previous "on" state only).
        if (store(true, KEY_CONSENT) === '1' && store(true, KEY_ON) === '1') start();
    };

    return core;
});
