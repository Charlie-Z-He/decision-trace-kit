"""Deterministic mechanism routing and evidence review for decision traceability."""
from fnmatch import fnmatchcase
import json
import math
from pathlib import Path
import re
import subprocess

from .util import check_output, file_hash


def select(package, groups, *, replaced=None):
    """Select active, applicable concepts from a caller-provided mechanism registry."""
    declared = set(package.get("mechanisms", []))
    adjacent = set(package.get("adjacent_mechanisms", []))
    products = set(package.get("products", [])) | {package.get("deliverable")}
    paths = [p.replace(chr(92), "/") for p in package.get("paths", [])]
    unknown = (declared | adjacent) - {group["name"] for group in groups}
    if unknown:
        raise ValueError("未登记的机制：" + "、".join(sorted(unknown)))
    named = set(package.get("required_concept_anchors", []))
    eligible = {rule["anchor"] for group in groups if group["name"] in declared for rule in group["concepts"]
                if rule["status"] != "停用" and not (replaced and replaced(rule["anchor"]))}
    if named - eligible:
        raise ValueError("点名原件须属于已声明机制的现行条目：" + "、".join(sorted(named - eligible)))
    result = []
    for group in groups:
        hits = [p for p in paths if any(fnmatchcase(p, pattern) for pattern in group["paths"])]
        if group["name"] not in declared and group["name"] not in adjacent and not hits and not products.intersection(group["products"]):
            continue
        for rule in group["concepts"]:
            if rule["status"] == "停用" or (replaced and replaced(rule["anchor"])):
                continue
            stage_match = any(term in package.get("stage", "") for term in rule.get("stage_terms", []))
            if declared:
                direct = group["name"] in declared and (rule["anchor"] in named if named else stage_match)
            else:
                direct = bool(hits)
            tier = "必须交" if direct else ("自动过" if rule.get("probe") else "可待证")
            result.append(dict(rule, mechanism=group["name"], tier=tier,
                               trigger="声明" if group["name"] in declared else hits or ("邻接" if group["name"] in adjacent else "产物")))
    return result


def actual_changes(repo, base, head, routes, rows):
    unavailable = dict(status="取不到固定提交或登记仓",base=base,head=head)
    if not repo or not all(isinstance(x,str) and re.fullmatch("[0-9a-f]{40}",x) for x in (base,head)):
        return unavailable
    def git(*args):
        return check_output(["git","--no-optional-locks","-C",str(repo),*args],stderr=subprocess.PIPE)
    try:
        for revision in (base,head):
            if git("cat-file","-t",revision).strip()!=b"commit":
                return unavailable
        files = git("diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", base, head, "--").decode().split("\0")
    except (OSError,UnicodeError,subprocess.CalledProcessError):
        return unavailable
    required = {r["mechanism"] for r in rows if r.get("tier")=="必须交"}
    matched = {m:sorted(p for p in files if p and any(fnmatchcase(p,pat) for pat in patterns))
               for m,patterns in routes["implementations"].items()}
    return dict(status="已核",base=base,head=head,files=sorted(filter(None,files)),
                unexpected={m:ps for m,ps in matched.items() if ps and m not in required},
                untouched=sorted(m for m in required if not matched.get(m)))


def attach(attachment, rows, sources):
    if not rows:
        return
    entries = {r["anchor"]: r for r in attachment["required_reading"]}
    anchors = sorted({r["anchor"] for r in rows})
    for anchor in anchors:
        source = sources.get(anchor, {})
        row = entries.setdefault(anchor, dict(anchor=anchor, title=source.get("subject") or next(
            r["condition"] for r in rows if r["anchor"] == anchor), question=source.get("question",""),
            answer=source.get("answer",""), reviewed_fragments=[], pending_scope=True, must_read=True))
        row["via"] = "机制确定性附入"
    attachment["required_reading"] = list(entries.values())
    attachment["reference_titles"] = [r for r in attachment["reference_titles"] if r["anchor"] not in anchors]
    for key in ("planned_anchors","script_ids"):
        attachment[key] = sorted(set(attachment[key]).union(anchors))
    attachment["mechanism_concepts"] = rows
    attachment["concept_difference_template"] = {"differences": [], "readings": []}


def concept_key(row):
    return row.get("mechanism"),row.get("anchor"),row.get("criterion")


def measured(value):
    if isinstance(value, dict):
        return any(measured(v) for v in value.values())
    if isinstance(value, list):
        return any(measured(v) for v in value)
    return type(value) in (int,float) and math.isfinite(value)


def comparison(obs):
    if not isinstance(obs, dict):
        return False
    return any(measured(obs.get(on)) and measured(obs.get(off))
               for on,off in (("enabled", "disabled"), ("on", "off"), ("开启", "关闭")))


def review(rows, evidence, release=None, *, difference_file="concept-differences.json",
           ruling_exists=None, compare=None):
    """Resolve states from digest-bound evidence and an optional source receipt lookup.

    compare can validate a registered probe's domain-specific observation format.
    """
    expected={concept_key(r):r for r in rows}
    status=dict.fromkeys(expected,"待证")
    warnings, readings = [], []
    by_digest={ref["sha256"]:ref for ref in evidence}
    by_name={Path(ref["path"]).name:ref for ref in evidence}

    def read(ref):
        path=Path(ref["path"])
        if file_hash(path)!=ref["sha256"]:
            raise ValueError("证据摘要改变")
        return json.loads(path.read_bytes())

    candidates={}
    try:
        diff=by_name.get(difference_file)
        body=read(diff) if diff else {}
        for change in body.get("differences",[]):
            key=concept_key(change)
            if key not in expected:
                warnings.append("差异项的原件或判据待核")
            elif change.get("state")=="不适用" and str(change.get("reason") or "").strip():
                status[key]="已说明"
            elif change.get("state")=="已改动":
                if (change.get("new_receipt") != key[1] and ruling_exists
                        and ruling_exists(change.get("new_receipt"))):
                    status[key]="已改动"
                else:
                    warnings.append(str(key[1])+" 已改动，缺用户新裁定号")
        for item in body.get("readings",[]):
            ref=by_digest.get(item.get("sha256"))
            if ref:
                candidates[ref["sha256"]]=(ref,item.get("anchor"))
    except (ValueError,KeyError,TypeError,OSError,AttributeError) as exc:
        warnings.append("差异文件待核："+str(exc))
    for row in rows:
        probe=(row.get("probe") or {})
        ref=by_name.get(probe.get("file"))
        if ref:
            candidates[ref["sha256"]]=(ref,row["anchor"])
    for ref,anchor in candidates.values():
        try:
            result=read(ref)
            if result["anchor"]!=anchor or result.get("passed") is not True or not result.get("release"):
                continue
            if release and result["release"]!=release:
                continue
            for key,row in expected.items():
                probe=(row.get("probe") or {})
                native=bool(probe and (result["mechanism"], result["criterion"])==(probe["mechanism"],probe["criterion"]))
                if row["anchor"]!=anchor or (concept_key(result)!=key and not native):
                    continue
                observations = result.get("observations")
                passed = compare(observations, native) if compare else comparison(observations)
                if passed:
                    if status[key] in ("已改动","已说明"):
                        warnings.append(str(anchor)+" 差异与通过读数并存，保留差异状态")
                        continue
                    status[key]="已验证"
                    readings.append(dict(mechanism=key[0],anchor=anchor,criterion=key[2],evidence=ref,release=result["release"]))
        except (ValueError,KeyError,TypeError,OSError,AttributeError) as exc:
            warnings.append("对照读数待核："+str(exc))
    pending=[list(k) for k in status if status[k]=="待证"]
    missing=[list(k) for k,r in expected.items() if r.get("tier")=="必须交" and status[k]!="已验证"]
    if missing:
        warnings.append(f"必须交而未交 {len(missing)} 项")
    return dict(warnings=warnings,verified_readings=readings,pending=pending,required_missing=missing,
                counts={name:list(status.values()).count(name) for name in ("已验证","已说明","待证","已改动")},
                states=[dict(mechanism=k[0],anchor=k[1],criterion=k[2],state=v) for k,v in status.items()])


def streaks(rows):
    streak={}
    for entry in rows:
        for row in entry.get("concept_review",{}).get("states",[]):
            key=concept_key(row)
            streak[key]=streak.get(key,0)+1 if row["state"]=="待证" else 0
    return streak
