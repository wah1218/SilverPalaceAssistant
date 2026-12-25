"""咖啡工坊和紅藤秘弈的「領獎下限」用同一個數字。預設關；只同步這個數字，局數和份數不動。

打開那一刻，以正在看的那一頁為準。之後在任何一頁改，另一頁跟著改。兩邊能設的範圍不同，
超過另一邊的範圍就不動它，並在開關下面寫清楚，不會偷偷改成別的數字。
"""
from gui import row

import sp_scarlet
from sp_help import asked
from theme import Switch, label

WHERE = {"coffee": "rechallenge_min", "scarlet": "floor"}          # 功能 -> 它的設定名稱
RANGE = {"coffee": (0, 999), "scarlet": sp_scarlet.LIMITS["floor"]}
HELP = ("只管領獎：空閒行程（體力）太少時就不領，局數照樣打完，不會停下來。\n"
        "剛好等於這個數字時，咖啡工坊會領，紅藤秘弈不領。")


def other(f):
    return f.app.pages["scarlet" if f.key == "coffee" else "coffee"]


def get(f):
    return int(f.cfg[WHERE[f.key]])


def parts(f):
    """放在「領獎下限」下面的開關和說明。"""
    f.widgets["sync"] = s = Switch(f.app.cfg["floor_sync"], f"和{other(f).title}用同一個數字")
    f.widgets["sync.note"] = note = label("", "muted", True)
    s.toggled.connect(lambda on: turn(f, on))
    line = row(f"和{other(f).title}用同一個數字", "", s)
    line.itemAt(0).layout().addWidget(note)
    show(f)
    return line


def with_help(line):
    return asked(line, HELP)


def turn(f, on):
    f.app.remember("floor_sync", on)
    f.app.floor_from = f.key if on else ""
    if on:
        push(f)
    for x in (f, other(f)):
        show(x)


def push(f):
    """把這一頁的數字放到另一頁。"""
    o = other(f)
    if not f.app.cfg["floor_sync"] or f.cfg is None or o.cfg is None:
        return
    value, (lo, hi) = get(f), RANGE[o.key]
    f.app.floor_from = f.key
    if lo <= value <= hi and get(o) != value:
        o.change(WHERE[o.key], value)                   # 它也會叫 push，但數字已經一樣，不會來回
        f.app.floor_from = f.key
        if box := o.widgets.get("floor"):
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)
    show(o)


def busy(app, f):
    """這個功能正在跑，或排在正在跑的一鍵自動化裡。"""
    return app.current is f or bool(app.chain) and any(x is f for x, _ in app.chain.jobs)


def text(f):
    o, on = other(f), f.app.cfg["floor_sync"]
    if o.cfg is None:
        return f"{o.title}的設定檔讀不進來，先不能一起改"
    late = [x.title for x in (f, o) if busy(f.app, x)]
    tail = f"。{'、'.join(late)}這次已經開始，改了下次才生效" if late else ""
    if not on:
        return (f"打開後，{o.title}也會改成這裡的數字" if not late else tail[1:])
    mine, theirs = get(f), get(o)
    if o.unsaved:
        return f"{o.title}的設定沒有存成功，還沒一起改"
    if mine == theirs:
        return (f"{o.title}也改成 {mine} 了" if f.app.floor_from == f.key else f"{o.title}也是 {theirs}") + tail
    if mine > RANGE[o.key][1]:
        return f"{o.title}最多只能設 {RANGE[o.key][1]}，所以它維持 {theirs}" + tail
    return f"{o.title}現在是 {theirs}，改一下這裡的數字就會一起改" + tail


def show(f):
    if f.cfg is None or "sync" not in f.widgets:
        return
    s, note = f.widgets["sync"], f.widgets["sync.note"]
    s.blockSignals(True)
    s.setChecked(f.app.cfg["floor_sync"])
    s.blockSignals(False)
    s.setEnabled(other(f).cfg is not None)
    note.setText(text(f))
