#!/usr/bin/env python3
# device/list 원본 응답의 식별자를 가린다(관계 보존: 같은 원본 값은 같은 <id-N>).
# 사용: python redact-devicelist.py <원본.json> <가린본.json>   |   python redact-devicelist.py --selftest
# 가린본 UUID 잔존이 0이 아니면 exit 1. 서버에는 아무것도 쓰지 않는다.
import json
import re
import sys

UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
KEY_WORDS = ("uuid", "resource", "token", "serial", "mac", "user", "phone")


class Redactor:
    def __init__(self):
        self.ids = {}

    def _id(self, v):
        return self.ids.setdefault(str(v), "<id-%d>" % (len(self.ids) + 1))

    def walk(self, o, key=""):
        if isinstance(o, dict):
            return {k: self.walk(v, k) for k, v in o.items()}
        if isinstance(o, list):
            return [self.walk(v, key) for v in o]
        if isinstance(o, bool) or o is None:
            return o
        if any(w in key.lower() for w in KEY_WORDS):
            return self._id(o)
        if isinstance(o, str) and UUID_RE.search(o):
            return UUID_RE.sub(lambda m: self._id(m.group(0)), o)
        return o


def summary(devs):
    print("nickname | rootDevice | commaxDevice | sort:type:value(키 목록)")
    for d in devs:
        subs = ["%s:%s:%s(%s)" % (s.get("sort"), s.get("type"), s.get("value"),
                                  ",".join(sorted(s))) for s in d.get("subDevice", [])]
        print("%s | %s | %s | %s" % (d.get("nickname"), d.get("rootDevice"),
                                     d.get("commaxDevice"), "; ".join(subs)))


def selftest():
    # 합성 UUID는 조립해서 만든다(파일 본문에 리터럴이 없게)
    u = ["-".join([c * 8, c * 4, c * 4, c * 4, c * 12]) for c in "abc"]
    raw = [{"rootUuid": u[0], "nickname": "테스트등", "rootDevice": "dimmer", "commaxDevice": "light",
            "resourceNo": int("123" + "4567"),
            "subDevice": [{"subUuid": u[1], "sort": "switchBinary", "type": "readWrite", "value": "on"},
                          {"subUuid": u[2], "sort": "dim", "type": "readWrite", "value": "3"}]},
           {"rootUuid": u[0], "nickname": "같은기기", "rootDevice": "switch", "commaxDevice": "light",
            "note": "ref " + u[1], "subDevice": []}]
    out = Redactor().walk(raw)
    text = json.dumps(out, ensure_ascii=False)
    assert not UUID_RE.search(text), "UUID 잔존"
    assert "1234567" not in text, "resourceNo 잔존"
    assert out[0]["rootUuid"] == out[1]["rootUuid"], "관계 보존 실패"
    assert out[0]["subDevice"][0]["subUuid"] in out[1]["note"], "문자열 속 UUID 관계 보존 실패"
    assert out[0]["rootUuid"] != out[0]["subDevice"][0]["subUuid"]
    s0 = out[0]["subDevice"][0]
    assert (s0["sort"], s0["type"], s0["value"]) == ("switchBinary", "readWrite", "on")
    assert out[0]["nickname"] == "테스트등" and out[0]["rootDevice"] == "dimmer"
    print("SELFTEST_OK")


def main(argv):
    if argv[1:] == ["--selftest"]:
        return selftest()
    if len(argv) != 3:
        sys.exit("usage: redact-devicelist.py <raw.json> <redacted.json> | --selftest")
    devs = json.load(open(argv[1], encoding="utf-8"))
    red = Redactor().walk(devs)
    with open(argv[2], "w", encoding="utf-8") as f:
        json.dump(red, f, ensure_ascii=False, indent=1)
    left = len(UUID_RE.findall(open(argv[2], encoding="utf-8").read()))
    summary(red if isinstance(red, list) else [])
    if left:
        print("FAIL UUID 잔존 %d" % left)
        sys.exit(1)
    print("REDACT_OK")


if __name__ == "__main__":
    main(sys.argv)
