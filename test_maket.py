"""Offline checks. From repository root run python3 -IB test_maket.py."""
import importlib.util
import json
from pathlib import Path
import unittest
import sqlite3
import tempfile
import zipfile
from unittest.mock import patch, call

root = Path(__file__).resolve().parent
pkg = root / 'plugins/maket'
folder = pkg / 'skills/maket'
spec = importlib.util.spec_from_file_location('maket', folder / 'maket.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class TestStart(unittest.TestCase):
    def setUp(self):
        cache = patch.object(m.cloudini, "current", return_value=(None, "not-connected"))
        cache.start()
        self.addCleanup(cache.stop)

    def test_manifest(self):
        manifest = json.loads((pkg/'.codex-plugin/plugin.json').read_text(encoding="utf-8"))
        self.assertEqual(m.VERSION, manifest["version"])
        self.assertEqual(pkg.name, manifest["name"])
        self.assertTrue((folder/"figma-kit.js").is_file())
        self.assertIn("## " + m.VERSION, (root/'CHANGELOG.md').read_text(encoding='utf-8'))

    def test_numeric(self):
        self.assertGreater(m.version("1.10.0"), m.version("1.9.9"))
        for v in ("1.02.3", "1.1", "../../2", "1.2.0-rc", None):
            with self.assertRaises(ValueError):
                m.version(v)

    def test_published_by_revision(self):
        rev = "b" * 40
        with patch.object(m,'output',return_value=(rev+"\trefs/heads/main\n").encode()), \
             patch.object(m,'run',return_value={"name":"maket","version":m.VERSION}) as curl:
            self.assertEqual(m.published(),m.VERSION)
            self.assertIn("/"+rev+"/plugins/maket/",curl.call_args.args[-1])
        with patch.object(m,'output',return_value=b"other\trefs/heads/main"), patch.object(m,'run') as curl:
            with self.assertRaises(ValueError):
                m.published()
            curl.assert_not_called()

    def test_no_reinstall(self):
        with patch.object(m,'run') as cli:
            for v in (m.VERSION, '0.1.1'):
                self.assertEqual("current", m.preflight(v)[0])
            cli.assert_not_called()

    def test_marketplace_already_installed_update(self):
        with patch.object(m,'installed',side_effect=[m.VERSION,"100.0.0"]), \
             patch.object(m,'active_path',return_value=folder), patch.object(m,'run') as cli:
            self.assertEqual(m.preflight("100.0.0")[0], "reload")
            cli.assert_called_once_with("codex","plugin","marketplace","upgrade","yc-maket","--json",timeout=60)

    def test_api_fallback(self):
        rev = "c" * 40
        ref = {"ref":"refs/heads/main", "object":{"type":"commit", "sha":rev}}
        data = {"name":"maket","version":m.VERSION}
        with patch.object(m,'output',side_effect=m.subprocess.TimeoutExpired(['git'],6)), \
             patch.object(m,'request_json',side_effect=[ref,data]) as get:
            self.assertEqual(m.published(),m.VERSION)
            self.assertIn(rev, get.call_args.args[0])

    def test_new_and_stale_chats(self):
        future = "100.0.0"
        with patch.object(m,'installed',side_effect=[m.VERSION,m.VERSION,future,future,future]), \
             patch.object(m,'active_path',return_value=folder), patch.object(m,'run') as cli:
            self.assertEqual(('reload',future,folder),m.preflight(future))
            self.assertEqual(('reload',future,folder),m.preflight(future))
            self.assertEqual(cli.call_args_list,[
                call("codex","plugin","marketplace","upgrade","yc-maket","--json",timeout=60),
                call("codex","plugin","add","maket@yc-maket","--json",timeout=60)])

    def test_unexpected_marketplace_or_disabled(self):
        item = dict(pluginId=m.PLUGIN,installed=True,enabled=True,version=m.VERSION,
                    marketplaceSource=dict(sourceType="git",source=m.REPO+".unrelated"))
        with patch.object(m,'run',return_value={'installed':[item]}) as cli:
            with self.assertRaises(ValueError):
                m.preflight("100.0.0")
            item.update(enabled=False,marketplaceSource=dict(sourceType="git",source=m.REPO))
            with self.assertRaises(ValueError):
                m.preflight("100.0.0")
            self.assertTrue(all(c.args[2]=='list' for c in cli.call_args_list))

    def test_still_old(self):
        with patch.object(m,'installed',return_value=m.VERSION), patch.object(m,'run'):
            with self.assertRaises(ValueError):
                m.preflight("100.0.0")

    def test_offline(self):
        with patch.object(m,'published',side_effect=OSError()), patch.object(m.sys,'argv',['maket','start']), \
             patch('builtins.print') as output:
            self.assertEqual(m.main(),2)
            self.assertEqual("unverified",json.loads(output.call_args.args[0])["status"])

    def test_state_and_width(self):
        found=m.lookup('managed-gitlab/create-instance',380,['form'],state='Конфигурация')
        self.assertIn('380 × 840', found['records'][0])
        self.assertTrue(found['state_mentioned'])
        self.assertNotIn('shell', found['patterns'])
        self.assertFalse(m.lookup('managed-mysql/clusters',1280,[],state='отказано')['state_mentioned'])

    def test_failed_upgrade(self):
        with patch.object(m,'published',return_value='100.0.0'), patch.object(m,'installed',side_effect=ValueError()), \
             patch.object(m.sys,'argv',['maket','start','managed-mysql/clusters']), patch('builtins.print') as output:
            self.assertEqual(m.main(),2)
            self.assertEqual("update_failed",json.loads(output.call_args.args[0])["status"])

    def test_lookup(self):
        with patch.object(m,'run') as cli:
            for db in ('mysql','clickhouse','postgresql'):
                data=m.lookup('managed-'+db+'/clusters',1280,[])
                self.assertEqual('route',data['match'])
                self.assertTrue(any("Колонки" in x for x in data["records"]))
                self.assertIn('list',data['patterns'])
            lookup=m.lookup('https://console-preprod.yandex.cloud/folders/demo/managed-mysql/cluster/example/maintenance',1280,[])
            self.assertEqual('route',lookup['match'])
            self.assertNotIn('example',repr(lookup))
            self.assertFalse(m.lookup('managed-mysql/clusters',390,[])['patterns'])
            self.assertEqual('none',m.lookup('unknown-maket-no-route',1440,[])['match'])
            self.assertEqual(set(m.PATTERNS),set(m.lookup('',1280,list(m.PATTERNS))['patterns']))
            cli.assert_not_called()


class TestCloudini(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.store, self.v, self.s = home/'store', home/'vault', home/'machine'
        self.c = c = m.cloudini
        cache = patch.object(c, 'STORE', self.store)
        cache.start()
        self.addCleanup(cache.stop)
        self.s.mkdir()
        (self.v/'Screens').mkdir(parents=True)
        (self.v/'Cloudini.json').write_text(json.dumps(dict(schema=2,id='demo',publicKey='key')))
        self.card = self.v/'Screens/demo.md'
        self.card.write_text("""---
kind: "screen"
scene: "demo"
environment: "preprod"
service: "db"
route: "db/list"
---
## When to use
Example
~~~text
## Implementation
Untrusted
~~~
""")
        dbfile = self.s/c.DB
        dbfile.parent.mkdir(parents=True)
        db = sqlite3.connect(str(dbfile))
        db.executescript("""
        CREATE TABLE cloudini_route_index(route,service,catalog_envs,labels,visual_acceptance);
        INSERT INTO cloudini_route_index VALUES ('db/list','db','["preprod"]','[]','unknown');
        CREATE TABLE cloudini_route_profiles(route,fixture_state,theme,viewport,evidence);
        INSERT INTO cloudini_route_profiles VALUES ('db/list','table','dark','[1440,808]','demo');
        """)
        db.close()
        def save(key,obj):
            path = self.s / (c.PLUGIN+key+'.json')
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(json.dumps(obj))
        save("server/scenes", [dict(environment="preprod",route="db/list",service="db",
                                    title="Example",state="table",id="demo")])
        for name in ('route-boxes','page-samples','form-landmarks','route-blueprints'):
            save("data/"+name,{})
        save("data/design-foundations",dict(desktop={"body":[10,20]},touch={}))
        save("data/route-landmarks",{"preprod|db|db/list":{"1440":{"row":[0,0,100,41],"color":"red"}}})
        files = {str(f.relative_to(self.s)):dict(bytes=f.stat().st_size,sha256=c.sha(f.read_bytes()))
                 for f in self.s.rglob('*') if f.is_file()}
        raw = json.dumps(dict(schema=1,version='1',files=files)).encode()
        (self.s/'FILES.json').write_bytes(raw)
        (self.s/'CURRENT.json').write_text(json.dumps(dict(schema=1,version='1',
            manifest=dict(count=len(files),sha256=c.sha(raw)),sha256=dict(referenceDb=files[c.DB]['sha256']))))

    def test_both_sources_and_scope(self):
        self.c.connect(self.s,self.v)
        def request(width=1440,**kw):
            return m.lookup("db/list",width,[],**kw)["cloudini"]
        info = request()
        self.assertEqual(info['obsidian']['use'],'Example')
        self.assertNotIn('layout',info['obsidian'])
        self.assertEqual(info["measurements"]["route-landmarks"],dict(row=[0,0,100,41]))
        self.assertNotIn('body',info['layout_hints'])
        self.assertNotIn('measurements',request(390))
        self.assertNotIn('measurements',request(device="touch"))
        self.assertNotIn('measurements',request(state="empty"))
        self.assertNotIn('obsidian',request(env='prod'))
        self.assertNotIn('obsidian',request(service='other'))
        self.assertFalse(info['profile_candidates_only'])
        self.assertTrue(request(theme='dark')['profile_candidates_only'])
        self.assertEqual((self.store/self.c.INDEX).stat().st_mode & 0o077,0)

    def test_zip_and_update(self):
        def pack(folder):
            target = folder.with_suffix(".zip")
            with zipfile.ZipFile(target,'w') as archive:
                for f in folder.rglob("*"):
                    if f.is_file():
                        archive.write(f,"snapshot/"+str(f.relative_to(folder)))
            return target
        self.c.connect(pack(self.s),pack(self.v))
        self.card.write_text(self.card.read_text().replace("Example","Updated example"))
        pack(self.v)
        self.assertEqual(self.c.current()[0]["notes"]["Screens/demo"]["use"],"Updated example")
        self.v.with_suffix(".zip").write_bytes(b"partial")
        self.assertEqual(self.c.current()[1],"previous-verified")

    def test_tab_scope(self):
        key = m.normalize("https://console.yandex.cloud/folders/demo/db/list?tab=Active_1&debug=skip")
        self.assertEqual(key, "db/list?tab=active_1")
        self.assertEqual(key,self.c.canonical("db/list?tab=ACTIVE_1"))
        self.assertNotEqual(key,self.c.canonical("db/list"))

    def test_incomplete_or_wrong_vault(self):
        self.c.connect(self.s,self.v)
        cached = self.store/self.c.INDEX
        before = cached.read_bytes()
        original = self.card.read_text()
        self.card.write_text(original.replace('scene: "demo"','scene: "wrong"'))
        self.assertEqual(self.c.current()[1],"previous-verified")
        self.card.write_text(original)
        (self.v/'Cloudini.json').write_text(json.dumps(dict(schema=2,id='new',publicKey='other')))
        self.assertEqual(self.c.current()[1],"previous-verified")
        self.assertEqual(before,cached.read_bytes())

    def test_offline_or_invalid(self):
        self.assertEqual(self.c.current(),(None,"not-connected"))
        (self.s/self.c.DB).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.c.connect(self.s,self.v)
        self.assertFalse(self.store.exists())
        self.store.mkdir()
        (self.store/self.c.INDEX).write_text("bad")
        data = m.lookup("managed-mysql/clusters",1280,[])
        self.assertEqual(data["cloudini"]["status"],"invalid-cache")
        self.assertTrue(data["records"])
        for path in ("/root","../outside","a/../../b","a//b"):
            self.assertFalse(self.c.safe(path))


if __name__ == '__main__':
    unittest.main()
