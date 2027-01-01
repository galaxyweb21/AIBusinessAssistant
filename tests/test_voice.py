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
const util = h => JSON.stringify(core.parseUtility(h));
for (const h of ['go back','Scroll down','scroll to the top','search for blue soap','stop listening','help','print this page','checkout','delete everything','refund the sale','log out'])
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
  if (!(core.parseUtility(e) || core.parsePageControl(e) || core.parseTill(e))) unparsed.push(e);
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
out.destructive_after_repair = ['delete the customer','log out','refund the sail','delete the account','sign out'].map(h =>
  JSON.stringify([core.parseTill(core.repairSpeech(h)), core.parseUtility(core.repairSpeech(h)), core.parsePageControl(core.repairSpeech(h))]));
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
        for phrase in ("delete everything", "refund the sale", "log out"):
            self.assertEqual(self.result["u:" + phrase], "null")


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
            self.assertEqual(self.result["t:" + phrase], "null")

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
            self.assertEqual(r["c:" + phrase], "null")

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
            self.assertEqual(json.loads(row), [None, None, None], row)
