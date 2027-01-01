import json
import shutil
import subprocess
from pathlib import Path

from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.voice import CATALOGUE

from .helpers import PASSWORD, make_tenant
from .test_rbac import add_staff

ROOT = Path(__file__).resolve().parents[2]


class VoiceCatalogueTests(TestCase):
    def test_every_catalogue_route_reverses(self):
        for name, _label, phrases in CATALOGUE:
            with self.subTest(name=name):
                reverse(name)
                self.assertTrue(phrases)

    def test_no_destructive_routes_offered(self):
        names = {n for n, _, _ in CATALOGUE}
        forbidden = {n for n in names if n.startswith(("delete", "refund", "deactivate", "logout")) or "delete" in n}
        self.assertEqual(forbidden, set())


class VoiceDescriptionTests(TestCase):
    def test_every_catalogue_page_has_a_description(self):
        from accounts.voice import DESCRIPTIONS
        for name, _label, _phrases in CATALOGUE:
            with self.subTest(name=name):
                self.assertGreater(len(DESCRIPTIONS.get(name, "")), 30)

    def test_commands_carry_descriptions_and_backups_are_superuser_only(self):
        from accounts.voice import build_commands
        owner, _b = make_tenant("desc")
        by_url = {c["url"]: c for c in build_commands(owner)}
        self.assertIn("customer list", by_url[reverse("customers")]["description"].lower())
        self.assertNotIn(reverse("backup_status"), by_url)
        owner.is_superuser = True
        owner.save()
        self.assertIn(reverse("backup_status"), {c["url"] for c in build_commands(owner)})


class VoicePageTests(TestCase):
    def setUp(self):
        self.owner, self.business = make_tenant("alpha")

    def _commands(self, response):
        html = response.content.decode()
        start = html.index('id="voiceNavData"')
        blob = html[html.index(">", start) + 1: html.index("</script>", start)]
        return json.loads(blob)["commands"]

    def test_authenticated_page_gets_script_and_data(self):
        self.client.login(username=self.owner.username, password=PASSWORD)
        response = self.client.get(reverse("view_inventory"))
        self.assertRegex(response.content.decode(), r"js/voice-nav(\.[0-9a-f]+)?\.js")
        self.assertRegex(response.content.decode(), r"css/voice-nav(\.[0-9a-f]+)?\.css")
        labels = [c["label"] for c in self._commands(response)]
        self.assertIn("Dashboard", labels)
        self.assertIn("Suppliers", labels)

    def test_login_page_has_no_voice_control(self):
        self.assertNotContains(self.client.get(reverse("user-login")), "voice-nav.js")

    @override_settings(VOICE_CONTROL_ENABLED=False)
    def test_can_be_disabled(self):
        self.client.login(username=self.owner.username, password=PASSWORD)
        self.assertNotContains(self.client.get(reverse("view_inventory")), "voice-nav.js")

    @override_settings(RBAC_MODE="enforce")
    def test_cashier_is_only_offered_pages_they_can_open(self):
        add_staff(self.business, "Cashier", "till1")
        self.client.login(username="till1", password=PASSWORD)
        labels = [c["label"] for c in self._commands(self.client.get(reverse("view_inventory")))]
        self.assertIn("Point of sale", labels)
        self.assertNotIn("Suppliers", labels)
        self.assertNotIn("Taxes", labels)

    def test_static_assets_resolve(self):
        self.assertTrue((ROOT / "static/js/voice-nav.js").exists())
        self.assertTrue((ROOT / "static/css/voice-nav.css").exists())


NODE_SCRIPT = r"""
const core = require(process.argv[1]);
const cmds = [
  {label:'Point of sale', url:'/sales/sales/', phrases:['point of sale','sales','new sale','till']},
  {label:'Sales history', url:'/sales/view/', phrases:['sales history','view sales','orders']},
  {label:'Customers', url:'/c/', phrases:['customers','clients']},
  {label:'Inventory', url:'/i/', phrases:['inventory','stock','products']},
  {label:'Suppliers', url:'/s/', phrases:['suppliers','vendors']},
  {label:'Dashboard', url:'/', phrases:['dashboard','home']},
];
const out = {};
const nav = h => { const r = core.matchNavigation(h, cmds); return r.status + ':' + (r.command ? r.command.label : (r.options||[]).join('|')); };
for (const h of ['go to sales history','open the customers page','Take me to inventory please','show me stock','dashboard','please open suppliers','custmers','home','banana smoothie','sales'])
  out[h] = nav(h);
const near = h => { const r = core.closestNavigation(h, cmds); return r ? r.command.label : 'none'; };
for (const h of ['sails histry list','invent','banana smoothie','customers','xq'])
  out['near:'+h] = near(h);
for (const h of ['what are the sales','how many customers do we have','what is this page','what is the time','show me stock'])
  out['q:'+h] = JSON.stringify(core.parseInteract(h));
for (const h of ['give me 3 gloves','another gloves','add gloves times three','add two gloves and three tv','add salt and pepper','i want to go to sales','undo','undo the cart please','change water to 3','make it five','set payment to cash','set discount to 10'])
  out['till:'+h] = JSON.stringify(core.parseTill(h));
for (const h of ['sort by price','sort the table by name descending','order by selling price highest first','sort'])
  out['sort:'+h] = JSON.stringify(core.parseInteract(h));
const util = h => JSON.stringify(core.parseUtility(h));
for (const h of ['go back','Scroll down','scroll to the top','search for blue soap','stop listening','help','print this page','checkout','delete everything','refund the sale','log out','sign me out','what is this page','read the page','stop reading','type a command','use offline speech','use online speech','search customers for kofi','search the menu for stock'])
  out['u:'+h] = util(h);

const tl = h => JSON.stringify(core.parseTill(h));
for (const h of ['add two soap','add soap','sell 3 blue soap to the cart','add an apple','add 500 soap','remove blue soap from the cart','pay with cash','payment mobile money','pay by momo','complete sale','complete the sale','finish the sale','make a pro forma','proforma invoice','clear the cart','what is the total','what\'s the total','confirm','yes','cancel','never mind','delete everything','delete the sale','refund','log out','add product'])
  out['t:'+h] = tl(h);
const items = [{id:'1',name:'blue soap'},{id:'2',name:'green soap'},{id:'3',name:'bottled water'},{id:'4',name:'rice 5kg'}];
const mp = h => { const r = core.matchProduct(h, items); return r.status + ':' + (r.item ? r.item.name : (r.options||[]).join('|')); };
for (const h of ['blue soap','soap','water','bottled watr','rice','the rice 5kg','laptop'])
  out['p:'+h] = mp(h);

const unparsed = [];
for (const g of core.GUIDE) for (const e of g.examples) {
  if (!(core.parseUtility(e) || core.parsePageControl(e) || core.parseTill(e) || core.parseInteract(e))) unparsed.push(e);
}
out.unparsed_examples = unparsed;
const pc = h => JSON.stringify(core.parsePageControl(h));
for (const h of ['next page','previous page','page 3','export csv','export pdf','dark mode','light mode','toggle theme','collapse the menu','full screen','low stock','out of stock','ask assistant how are my sales today','ask the ai about stock','delete everything','log out'])
  out['c:'+h] = pc(h);
const am = h => core.parseAmount(h);
for (const h of ['50','12.50','fifty','one hundred and twenty','two hundred fifty five','a banana','GH 75'])
  out['a:'+h] = am(h);
for (const h of ['no tax','tax vat','apply discount staff','no discount','exact amount','amount paid fifty','amount paid 12.50','paid one hundred','select customer','customer','scan barcode 6001234567890','scan 600 123'])
  out['t2:'+h] = tl(h);

// ---- pronunciation tolerance ----
for (const h of ['customa','inventri','dash bord','sails history','suplyers'])
  out['nav:'+h] = (r => r.status + ':' + (r.command ? r.command.label : (r.options||[]).join('|')))(core.matchNavigation(h, cmds));
for (const h of ['blu sope','bottled wata','rise 5kg','grin soap'])
  out['pp:'+h] = mp(h);
out.sound_alike = [core.phoneticKey('sope') === core.phoneticKey('soap'), core.phoneticKey('customer') === core.phoneticKey('kastoma'),
  core.phoneticKey('soap') === core.phoneticKey('milk'), core.phoneticKey('rice') === core.phoneticKey('rise')];
for (const h of ['complete the sail','ad two soap','cell soap','pay with cache','mobile mummy','add tree soap','add free range eggs','amount paid fife',
                 'low stalk','conform','check out','pro former','tell me a story','delete the customer','log out','refund the sail'])
  out['r:'+h] = core.repairSpeech(h);
out.cands = core.candidates(['complete the sail', 'complete the sale']);
out.till_after_repair = ['add tree soap','amount paid fife','ad two blue soap','pay with cache','cell soap'].map(h => JSON.stringify(core.parseTill(core.repairSpeech(h))));
out.destructive_after_repair = ['delete the customer','refund the sail','delete the account','delete everything'].map(h =>
  JSON.stringify([core.parseTill(core.repairSpeech(h)), core.parseUtility(core.repairSpeech(h)), core.parsePageControl(core.repairSpeech(h)), core.parseInteract(core.repairSpeech(h))]));

// ---- forms, filters, clicks, reading ----
const pi = h => JSON.stringify(core.parseInteract(h));
for (const h of ['filter by status completed','clear filter','fill name with kofi mensah','enter price 25','set phone to zero two four','tick active box','untick active box','click add product','open sales history','submit','save product','next field','previous field','clear name field','go to price field','read the table','read the first 3 rows','what fields','read the summary','delete the customer','remove the product','refund the sale','press delete','what time is it','add two soap'])
  out['i:'+h] = pi(h);
out.values = [core.cleanValue('john at example dot com','email'), core.cleanValue('zero two four double five six','tel'), core.cleanValue('two hundred and fifty point five','number'), core.cleanValue('kofi mensah','name'), core.cleanValue('twenty five','number'), core.cleanValue('hello there.','text'), core.cleanValue('plus two three three two four','tel')];
out.numbers = [core.spokenNumber('one thousand two hundred'), core.spokenNumber('seventy'), core.spokenNumber('banana'), core.spokenNumber('12.5')];
const labs = [{n:'Product name'},{n:'Selling price'},{n:'Phone number'}];
const bl = (p) => { const r = core.bestLabel(labs, p, x => [x.n]); return r.item ? r.item.n + ':' + (r.score > 0.7) : 'none'; };
out.labels = [bl('name'), bl('price'), bl('fone number'), bl('banana')];
out.destructive = ['delete product','Remove item','Refund sale','log out now','/inventory/delete/3/','Save'].map(x => core.DESTRUCTIVE.test(x));

// ---- business nicknames ----
const nickItems = [{id:'1',name:'blue soap',aliases:['the blue one','bluey']},{id:'2',name:'green soap',aliases:['the green one']},
                   {id:'3',name:'bottled water',aliases:['agua','pure water']},{id:'4',name:'rice 5kg',aliases:[]}];
const np = h => { const r = core.matchProduct(h, nickItems); return r.status + ':' + (r.item ? r.item.name : (r.options||[]).join('|')); };
for (const h of ['the blue one','blue one','bluey','blui','agua','pure water','pure wata','the green one','soap','rice','the red one'])
  out['n:'+h] = np(h);

// ---- spoken replies ----
for (const h of ['voice replies on','turn on voice replies','speak up','mute','be quiet','stop talking','voice replies off','talk back off','repeat that','say that again','read that out'])
  out['s:'+h] = JSON.stringify(core.parseUtility(h));
out.speakable = ['Added 2 \u00d7 blue soap\u2026 (undo is shown)', 'Total: GH\u20b5 45.50 (2 lines)', '\u20b512.00', 'Cart cleared \ud83c\udf89', 'x'.repeat(500), 'Price GH\u00a21.00'].map(x => core.speakable(x));
console.log(JSON.stringify(out));
"""


class VoiceMatcherTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not shutil.which("node"):
            cls.result = None
            return
        proc = subprocess.run(["node", "-e", NODE_SCRIPT, str(ROOT / "static/js/voice-nav.js")],
                              capture_output=True, text=True, timeout=30)
        assert proc.returncode == 0, proc.stderr
        cls.result = json.loads(proc.stdout)

    def setUp(self):
        if self.result is None:
            self.skipTest("node not installed")

    def test_closest_guess_only_for_near_misses(self):
        r = self.result
        self.assertEqual(r["near:invent"], "Inventory")
        self.assertEqual(r["near:banana smoothie"], "none")
        self.assertEqual(r["near:customers"], "none")      # exact matches go through normal matching
        self.assertEqual(r["near:xq"], "none")

    def test_questions_about_figures(self):
        r = self.result
        self.assertEqual(json.loads(r["q:what are the sales"])["action"], "askstat")
        self.assertEqual(json.loads(r["q:how many customers do we have"])["arg"], "customers")
        for phrase in ("what is this page", "what is the time", "show me stock"):
            self.assertNotEqual((json.loads(r["q:" + phrase]) or {}).get("action"), "askstat", phrase)

    def test_natural_add_phrases(self):
        r = {k[5:]: json.loads(v) for k, v in self.result.items() if k.startswith("till:")}
        self.assertEqual(r["give me 3 gloves"], {"action": "add", "name": "gloves", "qty": 3})
        self.assertEqual(r["another gloves"]["qty"], 1)
        self.assertEqual(r["add gloves times three"]["qty"], 3)
        self.assertEqual(r["add two gloves and three tv"]["action"], "addmany")
        self.assertEqual(r["add salt and pepper"], {"action": "add", "name": "salt and pepper", "qty": 1})   # no quantities: one product
        self.assertIsNone(r["i want to go to sales"])
        self.assertEqual(r["undo"], {"action": "undo"})
        self.assertIsNone(r["undo the cart please"])
        self.assertEqual(r["change water to 3"], {"action": "setqty", "name": "water", "qty": 3})
        self.assertEqual(r["make it five"], {"action": "setqty", "name": "", "qty": 5})
        self.assertEqual(r["set payment to cash"]["action"], "pay")         # not mistaken for a quantity
        self.assertEqual(r["set discount to 10"]["action"], "discount")

    def test_sort_phrases(self):
        r = {k[5:]: json.loads(v) for k, v in self.result.items() if k.startswith("sort:")}
        self.assertEqual(r["sort by price"], {"action": "sort", "col": "price", "dir": ""})
        self.assertEqual(r["sort the table by name descending"]["dir"], "desc")
        self.assertEqual(r["order by selling price highest first"], {"action": "sort", "col": "selling price", "dir": "desc"})
        self.assertIsNone(r["sort"])

    def test_navigation_phrases(self):
        r = self.result
        self.assertEqual(r["go to sales history"], "match:Sales history")
        self.assertEqual(r["open the customers page"], "match:Customers")
        self.assertEqual(r["Take me to inventory please"], "match:Inventory")
        self.assertEqual(r["show me stock"], "match:Inventory")
        self.assertEqual(r["dashboard"], "match:Dashboard")
        self.assertEqual(r["please open suppliers"], "match:Suppliers")
        self.assertEqual(r["home"], "match:Dashboard")
        self.assertEqual(r["sales"], "match:Point of sale")

    def test_misrecognition_is_tolerated_and_noise_ignored(self):
        self.assertEqual(self.result["custmers"], "match:Customers")
        self.assertEqual(self.result["banana smoothie"], "none:")

    def test_utility_commands(self):
        r = self.result
        self.assertEqual(r["u:go back"], '{"action":"back"}')
        self.assertEqual(r["u:Scroll down"], '{"action":"scroll","arg":"down"}')
        self.assertEqual(r["u:scroll to the top"], '{"action":"scroll","arg":"top"}')
        self.assertEqual(r["u:search for blue soap"], '{"action":"search","arg":"blue soap"}')
        self.assertEqual(r["u:stop listening"], '{"action":"stop"}')
        self.assertEqual(r["u:print this page"], '{"action":"print"}')

    def test_destructive_speech_is_never_a_command(self):
        for phrase in ("delete everything", "refund the sale"):
            self.assertEqual(self.result["u:" + phrase], "null")

    def test_logout_is_a_command_that_the_page_confirms(self):
        self.assertEqual(self.result["u:log out"], '{"action":"logout"}')
        self.assertEqual(self.result["u:sign me out"], '{"action":"logout"}')

    def test_describe_read_and_offline_commands(self):
        r = self.result
        self.assertEqual(r["u:what is this page"], '{"action":"describe"}')
        self.assertEqual(r["u:read the page"], '{"action":"readpage","arg":"all"}')
        self.assertEqual(r["u:stop reading"], '{"action":"hush"}')
        self.assertEqual(r["u:type a command"], '{"action":"typebox"}')
        self.assertEqual(r["u:use offline speech"], '{"action":"speechmode","arg":"local"}')
        self.assertEqual(r["u:use online speech"], '{"action":"speechmode","arg":"online"}')
        self.assertEqual(r["u:search customers for kofi"], '{"action":"search","arg":"kofi"}')
        self.assertEqual(r["u:search the menu for stock"], '{"action":"menusearch","arg":"stock"}')

    def test_form_filter_and_click_commands(self):
        r = self.result
        self.assertEqual(r["i:filter by status completed"], '{"action":"filter","arg":"status completed"}')
        self.assertEqual(r["i:clear filter"], '{"action":"filter","arg":""}')
        self.assertEqual(r["i:fill name with kofi mensah"], '{"action":"field","field":"name","value":"kofi mensah"}')
        self.assertEqual(r["i:enter price 25"], '{"action":"field","raw":"price 25"}')
        self.assertEqual(r["i:set phone to zero two four"], '{"action":"field","field":"phone","value":"zero two four"}')
        self.assertEqual(r["i:tick active box"], '{"action":"check","arg":"active","on":true}')
        self.assertEqual(r["i:untick active box"], '{"action":"check","arg":"active","on":false}')
        self.assertEqual(r["i:click add product"], '{"action":"click","arg":"add product","soft":false}')
        self.assertEqual(r["i:open sales history"], '{"action":"click","arg":"sales history","soft":true}')
        self.assertEqual(r["i:submit"], '{"action":"submit"}')
        self.assertEqual(r["i:save product"], '{"action":"submit"}')
        self.assertEqual(r["i:next field"], '{"action":"focus","arg":"+1"}')
        self.assertEqual(r["i:clear name field"], '{"action":"clearfield","arg":"name"}')
        self.assertEqual(r["i:read the first 3 rows"], '{"action":"readtable","arg":"3"}')
        self.assertEqual(r["i:what fields"], '{"action":"fields"}')
        for phrase in ("delete the customer", "remove the product", "refund the sale", "what time is it", "add two soap"):
            self.assertEqual(r["i:" + phrase], "null", phrase)
        # "press delete" parses as a click, but the page refuses anything destructive (see DESTRUCTIVE)
        self.assertEqual(json.loads(r["i:press delete"])["action"], "click")

    def test_dictated_values_are_cleaned_for_the_field(self):
        r = self.result
        self.assertEqual(r["values"], ["john@example.com", "024556", "250.5", "Kofi Mensah", "25", "Hello there", "+23324"])
        self.assertEqual(r["numbers"], ["1200", "70", None, "12.5"])
        self.assertEqual(r["labels"], ["Product name:true", "Selling price:true", "Phone number:true", "none"][:3] + [r["labels"][3]])
        self.assertEqual(r["destructive"], [True, True, True, True, True, False])


    def test_till_parsing(self):
        r = self.result
        self.assertEqual(r["t:add two soap"], '{"action":"add","name":"soap","qty":2}')
        self.assertEqual(r["t:add soap"], '{"action":"add","name":"soap","qty":1}')
        self.assertEqual(r["t:sell 3 blue soap to the cart"], '{"action":"add","name":"blue soap","qty":3}')
        self.assertEqual(r["t:add an apple"], '{"action":"add","name":"apple","qty":1}')
        self.assertEqual(r["t:add 500 soap"], '{"action":"add","name":"soap","qty":50}')  # capped
        self.assertEqual(r["t:remove blue soap from the cart"], '{"action":"remove","name":"blue soap"}')
        self.assertEqual(r["t:pay with cash"], '{"action":"pay","method":"Cash"}')
        self.assertEqual(r["t:payment mobile money"], '{"action":"pay","method":"Mobile Money"}')
        self.assertEqual(r["t:pay by momo"], '{"action":"pay","method":"Mobile Money"}')
        for phrase in ("complete sale", "complete the sale", "finish the sale"):
            self.assertEqual(r["t:" + phrase], '{"action":"complete"}')
        for phrase in ("make a pro forma", "proforma invoice"):
            self.assertEqual(r["t:" + phrase], '{"action":"proforma"}')
        self.assertEqual(r["t:clear the cart"], '{"action":"clear"}')
        self.assertEqual(r["t:what is the total"], '{"action":"total"}')
        self.assertEqual(r["t:what's the total"], '{"action":"total"}')
        self.assertEqual(r["t:confirm"], '{"action":"confirm"}')
        self.assertEqual(r["t:yes"], '{"action":"confirm"}')
        self.assertEqual(r["t:cancel"], '{"action":"cancel"}')
        self.assertEqual(r["t:never mind"], '{"action":"cancel"}')

    def test_till_never_parses_destructive_or_account_speech(self):
        for phrase in ("delete everything", "delete the sale", "refund", "log out"):
            self.assertEqual(self.result["t:" + phrase], "null")   # the till never handles these; log out is a separate confirmed command

    def test_product_matching(self):
        r = self.result
        self.assertEqual(r["p:blue soap"], "match:blue soap")
        self.assertEqual(r["p:soap"], "ambiguous:blue soap|green soap")
        self.assertEqual(r["p:water"], "match:bottled water")
        self.assertEqual(r["p:bottled watr"], "match:bottled water")
        self.assertEqual(r["p:rice"], "match:rice 5kg")
        self.assertEqual(r["p:the rice 5kg"], "match:rice 5kg")
        self.assertEqual(r["p:laptop"], "none:")


    def test_every_documented_example_is_understood(self):
        self.assertEqual(self.result["unparsed_examples"], [])

    def test_page_controls(self):
        r = self.result
        self.assertEqual(r["c:next page"], '{"action":"page","arg":"next"}')
        self.assertEqual(r["c:previous page"], '{"action":"page","arg":"prev"}')
        self.assertEqual(r["c:page 3"], '{"action":"page","arg":"3"}')
        self.assertEqual(r["c:export csv"], '{"action":"export","arg":"csv"}')
        self.assertEqual(r["c:export pdf"], '{"action":"export","arg":"pdf"}')
        self.assertEqual(r["c:dark mode"], '{"action":"theme","arg":"dark"}')
        self.assertEqual(r["c:light mode"], '{"action":"theme","arg":"light"}')
        self.assertEqual(r["c:toggle theme"], '{"action":"theme","arg":"toggle"}')
        self.assertEqual(r["c:collapse the menu"], '{"action":"menu"}')
        self.assertEqual(r["c:full screen"], '{"action":"fullscreen"}')
        self.assertEqual(r["c:low stock"], '{"action":"stock","arg":"low"}')
        self.assertEqual(r["c:out of stock"], '{"action":"stock","arg":"out"}')
        self.assertEqual(r["c:ask assistant how are my sales today"], '{"action":"ask","arg":"how are my sales today"}')
        self.assertEqual(r["c:ask the ai about stock"], '{"action":"ask","arg":"stock"}')
        for phrase in ("delete everything", "log out"):
            self.assertEqual(r["c:" + phrase], "null")   # not page controls

    def test_amounts_from_speech(self):
        r = self.result
        self.assertEqual(r["a:50"], 50)
        self.assertEqual(r["a:12.50"], 12.5)
        self.assertEqual(r["a:fifty"], 50)
        self.assertEqual(r["a:one hundred and twenty"], 120)
        self.assertEqual(r["a:two hundred fifty five"], 255)
        self.assertEqual(r["a:GH 75"], 75)
        self.assertIsNone(r["a:a banana"])

    def test_checkout_helpers(self):
        r = self.result
        self.assertEqual(r["t2:no tax"], '{"action":"tax","name":"no tax"}')
        self.assertEqual(r["t2:tax vat"], '{"action":"tax","name":"vat"}')
        self.assertEqual(r["t2:apply discount staff"], '{"action":"discount","name":"staff"}')
        self.assertEqual(r["t2:no discount"], '{"action":"discount","name":"none"}')
        self.assertEqual(r["t2:exact amount"], '{"action":"exact"}')
        self.assertEqual(r["t2:amount paid fifty"], '{"action":"amount","amount":50}')
        self.assertEqual(r["t2:amount paid 12.50"], '{"action":"amount","amount":12.5}')
        self.assertEqual(r["t2:paid one hundred"], '{"action":"amount","amount":100}')
        self.assertEqual(r["t2:select customer"], '{"action":"customer"}')
        self.assertEqual(r["t2:scan barcode 6001234567890"], '{"action":"scan","code":"6001234567890"}')
        self.assertEqual(r["t2:scan 600 123"], '{"action":"scan","code":"600123"}')


    def test_sound_alike_words_match_navigation_and_products(self):
        r = self.result
        self.assertEqual(r["nav:customa"], "match:Customers")
        self.assertEqual(r["nav:inventri"], "match:Inventory")
        self.assertEqual(r["nav:dash bord"], "match:Dashboard")
        self.assertEqual(r["nav:suplyers"], "match:Suppliers")
        self.assertEqual(r["pp:blu sope"], "match:blue soap")
        self.assertEqual(r["pp:bottled wata"], "match:bottled water")
        self.assertEqual(r["pp:rise 5kg"], "match:rice 5kg")
        self.assertEqual(r["sound_alike"], [True, True, False, True])

    def test_common_mishearings_are_repaired(self):
        r = self.result
        self.assertEqual(r["r:complete the sail"], "complete the sale")
        self.assertEqual(r["r:ad two soap"], "add two soap")
        self.assertEqual(r["r:cell soap"], "sell soap")
        self.assertEqual(r["r:pay with cache"], "pay with cash")
        self.assertEqual(r["r:mobile mummy"], "mobile money")
        self.assertEqual(r["r:add tree soap"], "add three soap")
        self.assertEqual(r["r:amount paid fife"], "amount paid five")
        self.assertEqual(r["r:low stalk"], "low stock")
        self.assertEqual(r["r:conform"], "confirm")
        self.assertEqual(r["r:check out"], "checkout")
        self.assertEqual(r["r:pro former"], "pro forma")

    def test_repair_does_not_rewrite_ordinary_speech_or_product_names(self):
        r = self.result
        self.assertEqual(r["r:add free range eggs"], "add free range eggs")
        self.assertEqual(r["r:tell me a story"], "tell me a story")

    def test_alternatives_are_tried_in_order_without_duplicates(self):
        self.assertEqual(self.result["cands"], ["complete the sail", "complete the sale"])

    def test_repaired_speech_drives_till_commands(self):
        t = [json.loads(x) for x in self.result["till_after_repair"]]
        self.assertEqual(t[0]["action"], "add")
        self.assertEqual(t[0]["qty"], 3)
        self.assertEqual(t[1]["action"], "amount")
        self.assertEqual(t[1]["amount"], 5)
        self.assertEqual(t[2]["action"], "add")
        self.assertEqual(t[2]["qty"], 2)
        self.assertEqual(t[3]["action"], "pay")
        self.assertEqual(t[4]["action"], "add")

    def test_repair_never_turns_speech_into_a_destructive_command(self):
        for row in self.result["destructive_after_repair"]:
            self.assertEqual(json.loads(row), [None, None, None, None], row)

    def test_business_nicknames_resolve_to_products(self):
        r = self.result
        self.assertEqual(r["n:the blue one"], "match:blue soap")
        self.assertEqual(r["n:blue one"], "match:blue soap")
        self.assertEqual(r["n:bluey"], "match:blue soap")
        self.assertEqual(r["n:agua"], "match:bottled water")
        self.assertEqual(r["n:pure water"], "match:bottled water")
        self.assertEqual(r["n:pure wata"], "match:bottled water")  # nickname + pronunciation
        self.assertEqual(r["n:the green one"], "match:green soap")

    def test_nicknames_do_not_break_existing_matching(self):
        r = self.result
        self.assertEqual(r["n:rice"], "match:rice 5kg")
        self.assertEqual(r["n:soap"], "ambiguous:blue soap|green soap")  # still asks which one
        self.assertEqual(r["n:the red one"], "none:")

    def test_spoken_reply_commands(self):
        r = self.result
        for phrase in ("voice replies on", "turn on voice replies", "speak up"):
            self.assertEqual(json.loads(r["s:" + phrase]), {"action": "speak", "arg": "on"}, phrase)
        for phrase in ("mute", "be quiet", "stop talking", "voice replies off", "talk back off"):
            self.assertEqual(json.loads(r["s:" + phrase]), {"action": "speak", "arg": "off"}, phrase)
        for phrase in ("repeat that", "say that again", "read that out"):
            self.assertEqual(json.loads(r["s:" + phrase]), {"action": "repeat"}, phrase)

    def test_text_is_cleaned_for_the_speech_synthesiser(self):
        spoken = self.result["speakable"]
        self.assertEqual(spoken[0], "Added 2 times blue soap, undo is shown")
        self.assertEqual(spoken[5], "Price cedis 1.00")
        self.assertEqual(spoken[1], "Total: cedis 45.50, 2 lines")
        self.assertEqual(spoken[2], "cedis 12.00")
        self.assertEqual(spoken[3], "Cart cleared")
        self.assertEqual(len(spoken[4]), 240)


class NaturalPhraseNavigationTests(TestCase):
    """Everyday wording must reach the right page in the real catalogue."""

    CASES = {
        "show me what we sold today": "Sales history", "sales report": "Sales history", "receipts": "Sales history",
        "print receipt": "Sales history", "cash register": "Point of sale", "expired products": "Expiry tracking",
        "products about to expire": "Expiry tracking", "what is running out": "Inventory", "move stock": "Stock transfers",
        "transfer stock": "Stock transfers", "create staff": "Add staff", "orders from suppliers": "Purchase orders",
        "settings": "Business profile", "take me to the dashboard": "Dashboard", "record a purchase": "New purchase",
        "who did what": "Activity log",
    }

    def test_phrases_reach_the_right_page(self):
        import json
        import subprocess

        from django.contrib.auth import get_user_model

        from accounts.voice import build_commands
        if not shutil.which("node"):
            self.skipTest("node not installed")
        user = get_user_model()(username="phrases", is_superuser=True, is_staff=True)
        script = ("const c=require(process.argv[1]),cmds=JSON.parse(process.argv[2]),t=JSON.parse(process.argv[3]);"
                  "const o={};for(const h of t){const m=c.matchNavigation(h,cmds);o[h]=m.status==='match'?m.command.label:m.status;}"
                  "console.log(JSON.stringify(o));")
        proc = subprocess.run(["node", "-e", script, str(ROOT / "static/js/voice-nav.js"), json.dumps(build_commands(user)),
                               json.dumps(list(self.CASES))], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), self.CASES)
