r"""i18n parity test: every language file has the same keys as en.json, and every key used in code/markup exists in en.json.
Run:  venv\Scripts\python.exe -I video_studio\tests\check_i18n.py"""
import glob, json, os, re, sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ST = os.path.join(HERE, "static")
en = json.load(open(os.path.join(ST, "i18n", "en.json"), encoding="utf8"))
bad = 0
for f in glob.glob(os.path.join(ST, "i18n", "*.json")):
    if f.endswith(("en.json", "languages.json")):
        continue
    d = json.load(open(f, encoding="utf8"))
    miss, extra = sorted(set(en) - set(d)), sorted(set(d) - set(en))
    for p in set(re.findall(r"\{(\w+)\}", " ".join(en.values()))):
        pass
    for k in set(en) & set(d):
        if sorted(re.findall(r"\{(\w+)\}", en[k])) != sorted(re.findall(r"\{(\w+)\}", d[k])):
            print("placeholder mismatch %s in %s" % (k, os.path.basename(f))); bad += 1
    print("%s: %d keys, missing %s, extra %s" % (os.path.basename(f), len(d), miss, extra))
    bad += len(miss) + len(extra)

used = set()
for f in glob.glob(os.path.join(ST, "*.html")) + glob.glob(os.path.join(ST, "*.js")):
    s = open(f, encoding="utf8").read()
    used |= set(re.findall(r'data-i18n(?:-ph|-title|-html)?="([^"]+)"', s))
    used |= set(re.findall(r'\bt\("([A-Za-z0-9_.]+)"', s))
    used |= set(re.findall(r'"((?:draft|fit|enh|kf|detail|job|c|t|tst)\.[a-z_0-9.]+)"', s))
for f in glob.glob(os.path.join(HERE, "*.py")):
    s = open(f, encoding="utf8").read()
    used |= set(re.findall(r'Msg\(\s*"([a-z_.0-9]+)"', s))
    used |= set(re.findall(r'"(node\.[a-z_0-9]+)"', s))
    used |= set(re.findall(r'"(note\.[a-z_0-9]+|tst\.(?:err|note)\.[a-z_0-9]+|err\.[a-z_0-9]+)"', s))
    used |= set(re.findall(r'\("(err\.[a-z_0-9]+|tst\.err\.[a-z_0-9]+)"', s))
dyn = {"mode.": ["t2v", "i2v", "flf"], "orient.": ["landscape", "portrait", "square"], "job.s_": ["ok", "error", "running", "queued", "cancelled"],
       "tst.s_": ["ok", "limit", "error", "oom", "timeout", "guard", "skipped", "stopped", "running"], "tst.st_": ["idle", "running", "finished", "failed", "stopped"],
       "fit.m_": ["fill", "fit", "stretch"], "fit.hint_": ["fill", "fit", "stretch"], "draft.label_": ["auto", "submitted", "before_load", "before_reset", "manual"]}
for pre, vals in dyn.items():
    used |= {pre + v for v in vals}
miss = sorted(k for k in used if k not in en and not k.endswith((".", "_")) and "." in k)
orphan = sorted(k for k in en if k.startswith("tip.") and k[4:] not in en and k not in ("tip.meter_vram", "tip.meter_ram", "tip.srvbtn", "tip.c_go")
                and k[4:] not in ("detail.load_all", "detail.only_prompt", "detail.take_seed"))
print("tip.* keys without a matching label key:", orphan)
miss += orphan
print("keys used in code but missing in en.json:", miss)
unused = sorted(k for k in en if k not in used)
print("keys in en.json not referenced statically (may be dynamic):", len(unused), unused[:40])
sys.exit(1 if (bad or miss) else 0)
