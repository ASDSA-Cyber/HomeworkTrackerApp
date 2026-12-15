# -*- coding: utf-8 -*-
# 班级三科作业上交智能统计系统 V1.1
# 作用：登记作业、按双阈值分三档、防重复、查漏、按学号查个人、三科统计、
#       生成/解析二维码、导出 CSV。
# 用法：
#   python 作业本统计程序.py          图形界面（默认）
#   python 作业本统计程序.py --cli    命令行菜单版（教室电脑没有图形界面时用）
# 数据结构：[{date, stuId, stuName, subject, status, submit_time}, ...]
import csv
import os
import re
import sys
from datetime import datetime

# ---- 图形界面库：只有开窗口才需要；命令行版（--cli）和自测脚本用不到它 ----
try:
    import tkinter as tk
    from tkinter import ttk, messagebox, filedialog
    TKINTER_IMPORT_ERROR = None
except Exception as exc:
    tk = None
    ttk = None
    messagebox = None
    filedialog = None
    TKINTER_IMPORT_ERROR = exc

# ---- 可选依赖：缺了也不影响登记、查漏、统计，只影响"生成二维码"按钮 ----
try:
    import qrcode
    QRCODE_IMPORT_ERROR = None
except Exception as exc:
    qrcode = None
    QRCODE_IMPORT_ERROR = exc

try:
    from PIL import Image, ImageTk
    PIL_IMPORT_ERROR = None
except Exception as exc:
    Image = None
    ImageTk = None
    PIL_IMPORT_ERROR = exc

# ---- 三档状态名（V1.1：第三档由「严重超时」改成「超时」，人家明明交了，只是太晚）----
STATUS_NORMAL = "正常上交"      # 不晚于应交时间
STATUS_LATE_EARLY = "晚交"      # 应交之后、截止之前
STATUS_LATE = "超时"            # 不早于截止时间（正好等于截止时间也算超时）
LATE_STATUS_SET = (STATUS_LATE_EARLY, STATUS_LATE)   # 算晚交次数时两档都算

CLASS_CONFIG_FILE = "class_config.txt"
DATA_FILE = "homework_data.txt"
TIME_CONFIG_FILE = "time_config.txt"
ROSTER_FILE = "student_roster.txt"

# 默认三科作业的“应交时间”和“截止时间”
DEFAULT_TIME_CFG = {
    "语文": {"due": "17:00", "deadline": "17:30"},
    "数学": {"due": "17:10", "deadline": "17:40"},
    "英语": {"due": "17:20", "deadline": "17:50"},
}

# 全部登记记录
allData = []


# ======================= 配置读写 =======================

def load_config():
    # 读取班级总人数配置，默认值为 48（四个小组、每组 12 人）。
    # 这个值会在设置页中保存到 class_config.txt。
    total = 48
    if os.path.exists(CLASS_CONFIG_FILE):
        try:
            with open(CLASS_CONFIG_FILE, "r", encoding="utf-8") as f:
                total = int(f.read().strip())
        except Exception:
            pass
    return total


def save_config(total_num):
    # 保存班级总人数配置，便于下次启动时直接恢复。
    with open(CLASS_CONFIG_FILE, "w", encoding="utf-8") as f:
        f.write(str(total_num))


def default_time_cfg():
    # 返回默认时间配置，避免直接写死在多个函数中。
    return {
        "语文": dict(DEFAULT_TIME_CFG["语文"]),
        "数学": dict(DEFAULT_TIME_CFG["数学"]),
        "英语": dict(DEFAULT_TIME_CFG["英语"]),
    }


def parse_time_cfg_value(raw_value):
    # 支持 "HH:MM|HH:MM" 或 "HH:MM,HH:MM" 两种格式。
    # 例如：17:00|17:30 或 17:00,17:30。
    value = str(raw_value).strip()
    if not value:
        return {"due": "17:00", "deadline": "17:30"}
    if "|" in value:
        due, deadline = value.split("|", 1)
        return {"due": due.strip(), "deadline": deadline.strip()}
    if "," in value:
        due, deadline = value.split(",", 1)
        return {"due": due.strip(), "deadline": deadline.strip()}
    return {"due": value, "deadline": value}


def load_time_config():
    """读取各科应交时间与截止时间"""
    t_cfg = default_time_cfg()
    if os.path.exists(TIME_CONFIG_FILE):
        try:
            with open(TIME_CONFIG_FILE, "r", encoding="utf-8") as f:
                for line in f.readlines():
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    sub, raw = line.split("=", 1)
                    sub = sub.strip()
                    if sub in ["语文", "数学", "英语"]:
                        t_cfg[sub] = parse_time_cfg_value(raw)
        except Exception:
            pass
    return t_cfg


def save_time_config(t_cfg):
    with open(TIME_CONFIG_FILE, "w", encoding="utf-8") as f:
        f.write("# 各科应交时间|截止时间，格式：HH:MM|HH:MM\n")
        for subject in ["语文", "数学", "英语"]:
            value = t_cfg.get(subject, default_time_cfg()[subject])
            if isinstance(value, dict):
                due = value.get("due", "17:00")
                deadline = value.get("deadline", due)
            else:
                due = str(value)
                deadline = str(value)
            f.write(f"{subject}={due}|{deadline}\n")


# ======================= 名单与查漏 =======================

def load_student_roster():
    """读取班级学生名单，返回 [(stuId, stuName), ...]，按学号升序。

    名单文件 student_roster.txt 每行格式：学号|姓名（也兼容逗号/空格分隔）。
    若文件不存在或为空，则从历史记录里收集出现过的学生作为兜底，
    并返回 roster_from_file=False 提醒调用方名单可能不全。
    """
    roster = []
    seen_ids = set()
    roster_from_file = False

    if os.path.exists(ROSTER_FILE):
        try:
            with open(ROSTER_FILE, "r", encoding="utf-8") as f:
                for line in f:
                    raw = line.strip()
                    if not raw or raw.startswith("#"):
                        continue
                    # 兼容 | , 空格 制表符 四种分隔
                    for sep in ("|", ",", "\t"):
                        if sep in raw:
                            parts = [p.strip() for p in raw.split(sep, 1)]
                            break
                    else:
                        parts = raw.split()
                    if len(parts) < 2:
                        continue
                    try:
                        sid = int(parts[0])
                    except ValueError:
                        continue
                    sname = parts[1].strip()
                    if not sname or sid in seen_ids:
                        continue
                    seen_ids.add(sid)
                    roster.append((sid, sname))
            if roster:
                roster_from_file = True
        except Exception:
            pass

    # 兜底：从历史记录里补充
    for r in allData:
        sid = r.get("stuId")
        sname = (r.get("stuName") or "").strip()
        if sid is None or not sname:
            continue
        if sid not in seen_ids:
            seen_ids.add(sid)
            roster.append((sid, sname))

    roster.sort(key=lambda x: x[0])
    return roster, roster_from_file


def get_missing_students(date_str, subject, roster):
    """根据名单返回指定日期/科目未录入的学生列表 [(sid, name), ...]。"""
    submitted_ids = {r["stuId"] for r in allData if r["date"] == date_str and r["subject"] == subject}
    return [(sid, name) for sid, name in roster if sid not in submitted_ids]


def calc_missing(date_str, subject, class_total):
    """查漏核心计算：返回（该日该科已录入人数, 还差几人未录入）。
    按「去重后的学号」数人，不按记录条数——同一人同一天若有多条记录
    （例如实验里三轮数据合成一份时），也只算一个人。"""
    students = {r["stuId"] for r in allData if r["date"] == date_str and r["subject"] == subject}
    count = len(students)
    return count, max(class_total - count, 0)


def calc_person_late(stu_id):
    """按学号查个人：返回（该生全部记录列表, 累计晚交/超时次数）。"""
    recs = [r for r in allData if r["stuId"] == stu_id]
    late = len([r for r in recs if r["status"] in LATE_STATUS_SET])
    return recs, late


def calc_subject_late():
    """三科统计：返回（各科晚交/超时次数字典, 最该管的一科）。"""
    subj_late = {"语文": 0, "数学": 0, "英语": 0}
    for r in allData:
        if r["status"] in LATE_STATUS_SET and r["subject"] in subj_late:
            subj_late[r["subject"]] += 1
    worst = max(subj_late, key=subj_late.get)
    return subj_late, worst


def get_subject_time_range(subject, time_cfg):
    value = time_cfg.get(subject, default_time_cfg()[subject])
    if isinstance(value, dict):
        due = value.get("due", "17:00")
        deadline = value.get("deadline", due)
    else:
        due = str(value)
        deadline = str(value)
    return due, deadline


# ======================= 日期与时间 =======================

def get_today_str():
    """今天的日期，格式 YYYYMMDD，由系统自动取，不由人手填。"""
    return datetime.now().strftime("%Y%m%d")


def normalize_date_input(date_text):
    # 统一将日期规范化为 YYYYMMDD，兼容中文日期、短横线、斜线、点号等输入。
    # 如：2026年09月30日、2026-09-30、2026/09/30、20260930 都会转成 20260930。
    text = str(date_text).strip()
    if not text:
        return get_today_str()
    if "年" in text or "月" in text or "日" in text:
        cleaned = text.replace("年", "-").replace("月", "-").replace("日", "")
        try:
            normalized = datetime.strptime(cleaned, "%Y-%m-%d")
            return normalized.strftime("%Y%m%d")
        except ValueError:
            pass
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y%m%d")
        except ValueError:
            continue
    if text.isdigit() and len(text) == 8:
        return text
    return get_today_str()


def format_date_display(date_text):
    text = str(date_text).strip()
    if not text:
        return ""
    if "年" in text and "月" in text and "日" in text:
        return text
    for fmt in ("%Y%m%d", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y年%m月%d日")
        except ValueError:
            continue
    return text


def is_valid_time(text):
    """时间格式校验：只认 0:00—23:59 的 HH:MM，挡住 25:99 这类手误。"""
    text = str(text).strip()
    if not re.fullmatch(r"\d{1,2}:\d{2}", text):
        return False
    hh, mm = text.split(":")
    return 0 <= int(hh) <= 23 and 0 <= int(mm) <= 59


def time_str_to_min(time_str):
    """HH:MM 转为从零点算起的总分钟数，只比大小就不会比错先后。"""
    hh, mm = map(int, time_str.split(":"))
    return hh * 60 + mm


def get_now_time_str():
    """获取当前系统时间字符串 HH:MM"""
    return datetime.now().strftime("%H:%M")


# ======================= 核心判定 =======================

def determine_status(submit_time, subject, time_cfg):
    """按“应交时间”和“截止时间”判定三档状态（时间都换成分钟再比大小）：
    正常上交：不晚于应交时间（正好等于应交时间也算按时交）
    晚交：晚于应交时间，但早于截止时间
    超时：不早于截止时间（正好等于截止时间也算超时）
    """
    due_time, deadline_time = get_subject_time_range(subject, time_cfg)
    submit_min = time_str_to_min(submit_time)
    due_min = time_str_to_min(due_time)
    deadline_min = time_str_to_min(deadline_time)
    if submit_min <= due_min:
        return STATUS_NORMAL
    if submit_min < deadline_min:
        return STATUS_LATE_EARLY
    return STATUS_LATE


# ======================= 数据读写 =======================

def load_data():
    global allData
    allData.clear()
    if not os.path.exists(DATA_FILE):
        return
    with open(DATA_FILE, "r", encoding="utf-8", newline="") as f:
        reader = csv.reader(f, delimiter="|")
        for row in reader:
            if not row or len(row) != 6:
                continue
            rec = {
                "date": row[0],
                "stuId": int(row[1]),
                "stuName": row[2],
                "subject": row[3],
                "status": row[4],
                "submit_time": row[5]
            }
            allData.append(rec)


def save_all_data():
    with open(DATA_FILE, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, delimiter="|", lineterminator="\n")
        for r in allData:
            writer.writerow([r['date'], r['stuId'], r['stuName'], r['subject'], r['status'], r['submit_time']])


# ======================= 扫码解析 =======================

def split_scan_line(line: str):
    # 扫码内容支持以下几种格式：
    # 1）"学号,姓名,科目"
    # 2）"学号:2 姓名:李思远 科目:数学"（标签写法）
    # 3）"20260926,2,李思远,数学"（兼容旧版四段码，第一段死日期一律丢掉）
    # 日期一律按扫码当天的系统日期补齐，不跟着码走。
    if line is None:
        return None

    raw = str(line).strip()
    if not raw:
        return None

    normalized = raw.replace("，", ",").replace("、", ",").replace("；", ",").replace("|", ",")
    normalized = normalized.replace("：", ":").replace("年", "-").replace("月", "-").replace("日", "")
    normalized = re.sub(r"\s+", "", normalized)

    label_patterns = [
        ("学号", r"学号[:：]?(.*?)(?=姓名|科目|日期|$)"),
        ("姓名", r"姓名[:：]?(.*?)(?=科目|日期|学号|$)"),
        ("科目", r"科目[:：]?(.*?)(?=日期|学号|姓名|$)"),
    ]

    label_values = {}
    for key, pattern in label_patterns:
        match = re.search(pattern, normalized, re.I)
        if match:
            value = match.group(1).strip().strip(",;|")
            if value:
                label_values[key] = value

    if {"学号", "姓名", "科目"}.issubset(label_values.keys()):
        try:
            date = get_today_str()
            stuId = int(label_values["学号"])
            name = label_values["姓名"]
            subj = label_values["科目"]
            if name and subj:
                return {"date": date, "stuId": stuId, "stuName": name, "subject": subj}
        except Exception:
            pass

    parts = [p.strip().strip(",;|") for p in normalized.split(",") if p and p.strip()]
    if len(parts) == 3:
        try:
            stuId = int(parts[0])
            name = parts[1]
            subj = parts[2]
            if name and subj:
                return {"date": get_today_str(), "stuId": stuId, "stuName": name, "subject": subj}
        except Exception:
            pass

    if len(parts) == 4:
        # 旧版四段码：第一段是打印那天写死的日期，一律丢掉，按扫码当天登记——
        # 码是打印的不会变，日子却天天变，日期必须跟着系统走（S-07 验证的就是这个）。
        try:
            stuId = int(parts[1])
            name = parts[2]
            subj = parts[3]
            if name and subj:
                return {"date": get_today_str(), "stuId": stuId, "stuName": name, "subject": subj}
        except Exception:
            pass

    return None


# ======================= 登记与唯一键 =======================

def is_record_repeat(date: str, stuId: int, subject: str):
    """唯一键：日期＋学号＋科目。同一天、同一人、同一科只准有一条。"""
    for r in allData:
        if r["date"] == date and r["stuId"] == stuId and r["subject"] == subject:
            return True
    return False


def add_record(date, stuId, stuName, subject, submit_time, time_cfg, status=None):
    if is_record_repeat(date, stuId, subject):
        return False
    if status is None:
        status = determine_status(submit_time, subject, time_cfg)

    new_rec = {
        "date": date,
        "stuId": stuId,
        "stuName": stuName,
        "subject": subject,
        "status": status,
        "submit_time": submit_time
    }
    allData.append(new_rec)
    save_all_data()
    return True


# ======================= 二维码 =======================

def _qr_safe_text(text):
    """姓名/科目里的分隔符要清掉，不然码里的三段会乱。"""
    return str(text).replace(",", "").replace("，", "").replace("|", "").strip()


def build_qr_content(stu_id, stu_name, subject):
    """使用带标签的文本编码学号、姓名和科目，避免扫码器漏掉中文科目。"""
    safe_name = _qr_safe_text(stu_name)
    safe_subject = _qr_safe_text(subject)
    return f"学号:{int(stu_id)} 姓名:{safe_name} 科目:{safe_subject}"


def build_qr_filename(stu_id, stu_name, subject):
    """文件名也不带日期：qr_学号_姓名_科目.png，打印一次能用一学期。"""
    return f"qr_{int(stu_id)}_{_qr_safe_text(stu_name)}_{_qr_safe_text(subject)}.png"


def make_qr_image(stu_id, stu_name, subject, save_dir=None):
    """生成二维码 PNG，返回保存路径。缺 qrcode/Pillow 时返回 None。"""
    if qrcode is None or Image is None:
        return None
    if save_dir is None:
        if getattr(sys, "frozen", False):
            save_dir = os.path.dirname(os.path.abspath(sys.executable))
        else:
            save_dir = os.path.dirname(os.path.abspath(__file__))
    save_path = os.path.join(save_dir, build_qr_filename(stu_id, stu_name, subject))
    qr = qrcode.QRCode(version=1, box_size=10, border=4)
    qr.add_data(build_qr_content(stu_id, stu_name, subject))
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="white")
    qr_img.save(save_path)
    return save_path


# ======================= 命令行菜单版（--cli） =======================

def read_cli_scan_line(prompt):
    """读取扫码枪输入，Windows 下使用宽字符接口保留中文。"""
    if os.name != "nt":
        return input(prompt)

    import msvcrt

    print(prompt, end="", flush=True)
    chars = []
    while True:
        char = msvcrt.getwch()
        if char in ("\r", "\n"):
            print()
            return "".join(chars)
        if char == "\003":
            raise KeyboardInterrupt
        if char in ("\x00", "\xe0"):
            msvcrt.getwch()
            continue
        if char in ("\b", "\x7f"):
            if chars:
                chars.pop()
                print("\b \b", end="", flush=True)
            continue
        chars.append(char)
        print(char, end="", flush=True)


def menu_set_class_total(class_total):
    print(f"当前班级总人数：{class_total}")
    raw = input("请输入新的班级总人数（回车保持原值）：").strip()
    if raw:
        try:
            class_total = int(raw)
            save_config(class_total)
            print(f"✅已保存班级总人数：{class_total}")
        except ValueError:
            print("班级总人数必须是数字")
    return class_total


def menu_input_record(class_total, time_cfg):
    print("\n====作业登记====")
    print("1 扫码枪录入")
    print("2 手动键盘录入")
    sel = input("请选择录入方式(1/2):").strip()
    now_submit_t = get_now_time_str()

    if sel == "1":
        print(f"\n👉请扫码，当前系统上交时间自动记录为 {now_submit_t}")
        scan_text = read_cli_scan_line("等待扫码输入：")
        info = split_scan_line(scan_text)
        if info is None:
            print("❌扫码解析失败，格式错误！")
            return
        print(f"解析得到：日期:{info['date']} 学号:{info['stuId']} 姓名:{info['stuName']} 科目:{info['subject']}")
        status = determine_status(now_submit_t, info["subject"], time_cfg)
        if not add_record(info["date"], info["stuId"], info["stuName"], info["subject"], now_submit_t, time_cfg, status):
            print("【警告】重复记录！该学生今日此科目已经登记，取消录入。")
            return
        print(f"✅登记成功！状态：{status}")

    elif sel == "2":
        date = input(f"输入日期(如{get_today_str()})，回车取今天:").strip() or get_today_str()
        try:
            sid = int(input("输入学号：").strip())
        except Exception:
            print("学号必须是数字")
            return
        name = input("输入学生姓名：").strip()
        print("科目选择：1语文 2数学 3英语")
        try:
            sub_idx = int(input("输入序号：").strip()) - 1
            subj = ["语文", "数学", "英语"][sub_idx]
        except Exception:
            print("科目输入错误")
            return
        status = determine_status(now_submit_t, subj, time_cfg)
        if not add_record(date, sid, name, subj, now_submit_t, time_cfg, status):
            print("【警告】重复记录！该学生今日此科目已经登记，取消录入。")
            return
        print(f"✅登记成功！状态：{status}")
    else:
        print("无效选择")


def menu_check_missing(class_total):
    print("\n====漏记检查====")
    chk_date = input(f"输入要检查的日期，回车取今天({get_today_str()})：").strip() or get_today_str()
    chk_subj = input("输入科目（语文/数学/英语）：").strip()
    normalized_date = normalize_date_input(chk_date)
    cnt, miss = calc_missing(normalized_date, chk_subj, class_total)
    print(f"已录入 {cnt} 人，班级总人数 {class_total}，还差 {miss} 人未录入")

    roster, roster_from_file = load_student_roster()
    # 按班级总人数强制补齐 1~N 学号，防止名单为空时误判"全部到齐"
    id_to_name = {sid: name for sid, name in roster}
    full_roster = []
    for sid in range(1, class_total + 1):
        name = id_to_name.get(sid) or "未登记姓名"
        full_roster.append((sid, name))
    missing_list = get_missing_students(normalized_date, chk_subj, full_roster)
    roster_incomplete = (not roster_from_file) or (len(id_to_name) < class_total)

    if miss <= 0:
        print("\n✅ 未发现漏记学生，全部到齐。")
        return

    if roster_incomplete:
        print(f"\n⚠️ 提示：未找到 {ROSTER_FILE} 或名单人数少于班级总人数，"
              f"未登记姓名的学号已按 1~{class_total} 自动补齐，"
              f"建议在 {ROSTER_FILE} 中按「学号|姓名」每行一个补全全班名单。")

    print(f"\n未录入学生名单（共 {len(missing_list)} 人）：")
    print(f"{'序号':<4}{'学号':<8}{'姓名':<14}{'备注':<10}")
    for idx, (sid, name) in enumerate(missing_list, start=1):
        remark = "" if name != "未登记姓名" else "（姓名待补）"
        print(f"{idx:<4}{sid:<8}{name:<14}{remark}")


def menu_query_student():
    print("\n====学生个人查询====")
    try:
        q_id = int(input("输入要查询的学生学号：").strip())
    except Exception:
        print("学号必须是数字")
        return
    recs, late = calc_person_late(q_id)
    if len(recs) == 0:
        print("没有找到该学生记录")
        return
    print(f"\n学号{q_id}全部记录：")
    for r in recs:
        print(f"{r['date']} {r['subject']} 上交时间:{r['submit_time']} 状态:{r['status']}")
    print(f"👉该学生累计晚交次数：{late}")


def menu_stat_class():
    print("\n====班级整体统计分析====")
    subj_late, worst = calc_subject_late()
    for subject in ["语文", "数学", "英语"]:
        print(f"{subject}晚交总次数：{subj_late[subject]}")
    print(f"\n💡分析建议：{worst}晚交次数最多，可以重点关注提醒。")


def menu_edit_time_config(time_cfg):
    print("\n====设置各科作业时间（格式HH:MM，例17:00）====")
    for subject in ["语文", "数学", "英语"]:
        due_time, deadline_time = get_subject_time_range(subject, time_cfg)
        print(f"当前设置：{subject} 应交={due_time} 截止={deadline_time}")
        new_due = input(f"请输入{subject}应交时间（回车保持原值）：").strip()
        if new_due:
            if not is_valid_time(new_due):
                print(f"❌「{new_due}」不是合法时间（应为 0:00—23:59 的 HH:MM），保持原值")
                continue
            time_cfg[subject]["due"] = new_due
        new_deadline = input(f"请输入{subject}截止时间（回车保持原值）：").strip()
        if new_deadline:
            if not is_valid_time(new_deadline):
                print(f"❌「{new_deadline}」不是合法时间（应为 0:00—23:59 的 HH:MM），保持原值")
                continue
            time_cfg[subject]["deadline"] = new_deadline
    save_time_config(time_cfg)
    print("✅时间保存完成！")


def run_cli():
    """命令行菜单版：教室电脑没有图形界面时用（python 作业本统计程序.py --cli）。"""
    class_total = load_config()
    time_cfg = load_time_config()
    while True:
        print("\n=========班级三科作业上交智能统计系统(Python版)=========")
        print(f"当前班级总人数：{class_total}")
        print("1 设置/修改班级总人数")
        print("2 登记作业记录（扫码/手动）")
        print("3 当日漏记核查")
        print("4 查询学生历史记录与晚交次数")
        print("5 班级三科整体统计分析")
        print("6 设置各科作业截止时间")
        print("0 退出程序")
        sel = input("\n请输入功能序号:").strip()
        if sel == "1":
            class_total = menu_set_class_total(class_total)
        elif sel == "2":
            menu_input_record(class_total, time_cfg)
        elif sel == "3":
            menu_check_missing(class_total)
        elif sel == "4":
            menu_query_student()
        elif sel == "5":
            menu_stat_class()
        elif sel == "6":
            menu_edit_time_config(time_cfg)
        elif sel == "0":
            print("再见！")
            break
        else:
            print("无效选择，请重新输入")


# ======================= 图形界面 =======================

class HomeworkTrackerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("班级三科作业上交统计系统")
        self.root.geometry("1000x680")
        self.root.minsize(900, 620)
        self.class_total = load_config()
        self.time_cfg = load_time_config()

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True, padx=12, pady=12)

        self.record_frame = ttk.Frame(self.notebook)
        self.setting_frame = ttk.Frame(self.notebook)
        self.query_frame = ttk.Frame(self.notebook)

        self.notebook.add(self.record_frame, text="登记作业")
        self.notebook.add(self.setting_frame, text="时间设置")
        self.notebook.add(self.query_frame, text="查询统计")

        self.build_record_tab()
        self.build_setting_tab()
        self.build_query_tab()
        self.refresh_records_table()

    def build_record_tab(self):
        # 登记作业页：日期、提交时间由系统自动取（只读），扫码登记、生成二维码，并显示历史记录表格。
        frm = self.record_frame
        ttk.Label(frm, text="日期:").grid(row=0, column=0, sticky="w", padx=10, pady=8)
        self.date_var = tk.StringVar(value=format_date_display(get_today_str()))
        # 日期不可编辑，始终显示系统当前日期
        ttk.Entry(frm, textvariable=self.date_var, width=18, state="readonly").grid(row=0, column=1, padx=10, pady=8)

        ttk.Label(frm, text="学号:").grid(row=1, column=0, sticky="w", padx=10, pady=8)
        self.stu_id_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.stu_id_var, width=18).grid(row=1, column=1, padx=10, pady=8)

        ttk.Label(frm, text="姓名:").grid(row=2, column=0, sticky="w", padx=10, pady=8)
        self.stu_name_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.stu_name_var, width=18).grid(row=2, column=1, padx=10, pady=8)

        ttk.Label(frm, text="科目:").grid(row=3, column=0, sticky="w", padx=10, pady=8)
        self.subject_var = tk.StringVar(value="语文")
        self.subject_combo = ttk.Combobox(frm, textvariable=self.subject_var, values=["语文", "数学", "英语"], state="readonly", width=16)
        self.subject_combo.grid(row=3, column=1, padx=10, pady=8, sticky="w")

        ttk.Label(frm, text="提交时间:").grid(row=4, column=0, sticky="w", padx=10, pady=8)
        self.submit_time_var = tk.StringVar(value=get_now_time_str())
        # 提交时间不可编辑，登记时自动取系统当前时间
        ttk.Entry(frm, textvariable=self.submit_time_var, width=18, state="readonly").grid(row=4, column=1, padx=10, pady=8)

        ttk.Label(frm, text="扫码文本:").grid(row=5, column=0, sticky="w", padx=10, pady=8)
        self.scan_var = tk.StringVar()
        self.scan_entry = ttk.Entry(frm, textvariable=self.scan_var, width=35)
        self.scan_entry.grid(row=5, column=1, padx=10, pady=8, sticky="w")
        self.scan_entry.bind('<Return>', lambda e: self.scan_register())
        ttk.Button(frm, text="扫码登记", command=self.scan_register).grid(row=5, column=2, padx=10)
        ttk.Button(frm, text="生成二维码", command=self.generate_qr_code).grid(row=5, column=3, padx=10)

        self.subject_hint = tk.StringVar(value="应交时间：--  截止时间：--")
        ttk.Label(frm, textvariable=self.subject_hint, foreground="#0066cc").grid(row=6, column=0, columnspan=3, sticky="w", padx=10, pady=8)
        self.subject_combo.bind("<<ComboboxSelected>>", lambda e: self.update_subject_hint())

        ttk.Button(frm, text="登记作业", command=self.add_record_from_form).grid(row=7, column=0, columnspan=3, padx=10, pady=16, sticky="ew")

        columns = ("date", "stuId", "stuName", "subject", "status", "submit_time")
        self.record_table = ttk.Treeview(frm, columns=columns, show="headings")
        for col in columns:
            self.record_table.heading(col, text={
                "date": "日期",
                "stuId": "学号",
                "stuName": "姓名",
                "subject": "科目",
                "status": "状态",
                "submit_time": "提交时间"
            }[col])
            self.record_table.column(col, width=120, anchor="center")
        self.record_table.grid(row=8, column=0, columnspan=4, padx=10, pady=(0, 10), sticky="nsew")
        frm.grid_columnconfigure(3, weight=1)
        frm.grid_rowconfigure(8, weight=1)
        self.update_subject_hint()

    def build_setting_tab(self):
        # 设置页：修改班级总人数和各科时间，保存到配置文件中。
        frm = self.setting_frame
        ttk.Label(frm, text="班级总人数:", font=("Microsoft YaHei", 10, "bold")).grid(row=0, column=0, sticky="w", padx=12, pady=12)
        self.class_total_var = tk.StringVar(value=str(self.class_total))
        ttk.Entry(frm, textvariable=self.class_total_var, width=12).grid(row=0, column=1, padx=12, pady=12, sticky="w")
        ttk.Button(frm, text="保存班级人数", command=self.save_class_total).grid(row=0, column=2, padx=12, pady=12)

        ttk.Label(frm, text="科目", font=("Microsoft YaHei", 10, "bold")).grid(row=1, column=0, padx=12, pady=6)
        ttk.Label(frm, text="应交时间", font=("Microsoft YaHei", 10, "bold")).grid(row=1, column=1, padx=12, pady=6)
        ttk.Label(frm, text="截止时间", font=("Microsoft YaHei", 10, "bold")).grid(row=1, column=2, padx=12, pady=6)

        self.time_entry_vars = {}
        for idx, subject in enumerate(["语文", "数学", "英语"], start=2):
            ttk.Label(frm, text=subject).grid(row=idx, column=0, padx=12, pady=10, sticky="w")
            due_time, deadline_time = get_subject_time_range(subject, self.time_cfg)
            due_var = tk.StringVar(value=due_time)
            deadline_var = tk.StringVar(value=deadline_time)
            self.time_entry_vars[subject] = {"due": due_var, "deadline": deadline_var}
            ttk.Entry(frm, textvariable=due_var, width=12).grid(row=idx, column=1, padx=12, pady=10)
            ttk.Entry(frm, textvariable=deadline_var, width=12).grid(row=idx, column=2, padx=12, pady=10)

        ttk.Button(frm, text="保存各科时间", command=self.save_time_settings).grid(row=5, column=0, columnspan=3, pady=20)

    def build_query_tab(self):
        # 查询页：按日期查询、按学号查个人、查漏、三科统计、导出CSV。
        frm = self.query_frame
        ttk.Label(frm, text="查询日期/学号:").grid(row=0, column=0, sticky="w", padx=10, pady=12)
        self.query_id_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.query_id_var, width=16).grid(row=0, column=1, padx=10, pady=12)
        ttk.Button(frm, text="查询", command=self.query_student_gui).grid(row=0, column=2, padx=10, pady=12)
        ttk.Button(frm, text="查个人", command=self.query_person_gui).grid(row=0, column=3, padx=10, pady=12)
        ttk.Button(frm, text="查漏", command=self.check_missing_gui).grid(row=0, column=4, padx=10, pady=12)
        ttk.Button(frm, text="三科统计", command=self.stat_class_gui).grid(row=0, column=5, padx=10, pady=12)
        ttk.Button(frm, text="导出CSV", command=self.export_csv).grid(row=0, column=6, padx=10, pady=12)

        columns = ("date", "subject", "submit_time", "status")
        self.query_table = ttk.Treeview(frm, columns=columns, show="headings")
        for col, text in zip(columns, ("日期", "科目", "提交时间", "状态")):
            self.query_table.heading(col, text=text)
            self.query_table.column(col, width=150, anchor="center")
        self.query_table.grid(row=1, column=0, columnspan=6, padx=10, pady=(0, 10), sticky="nsew")

        self.summary_var = tk.StringVar(value="已录入记录：0  条")
        ttk.Label(frm, textvariable=self.summary_var, foreground="#006600").grid(row=2, column=0, columnspan=6, sticky="w", padx=10, pady=6)

        for i in range(6):
            frm.grid_columnconfigure(i, weight=1)
        frm.grid_rowconfigure(1, weight=1)

    def update_subject_hint(self):
        subject = self.subject_var.get()
        due_time, deadline_time = get_subject_time_range(subject, self.time_cfg)
        self.subject_hint.set(f"应交时间：{due_time}  截止时间：{deadline_time}")

    def scan_register(self):
        # 扫码登记：解析扫码内容后自动完成登记，支持扫码枪连续录入（回车键触发）
        scan_text = self.scan_var.get().strip()
        if not scan_text:
            self.subject_hint.set("⚠️ 请先扫描或输入扫码内容")
            return
        info = split_scan_line(scan_text)
        if info is None:
            self.subject_hint.set("❌ 扫码格式错误，应为：学号,姓名,科目")
            return

        # 日期和提交时间由系统自动取，保证不会记错日子
        self.date_var.set(format_date_display(get_today_str()))
        self.submit_time_var.set(get_now_time_str())
        stu_id = info["stuId"]
        name_value = info["stuName"]
        subject_value = info["subject"]
        submit_time = self.submit_time_var.get().strip()

        self.stu_id_var.set(str(stu_id))
        self.stu_name_var.set(name_value)
        self.subject_var.set(subject_value)
        self.update_subject_hint()

        normalized_date = normalize_date_input(self.date_var.get())
        status = determine_status(submit_time, subject_value, self.time_cfg)
        if not add_record(normalized_date, stu_id, name_value, subject_value, submit_time, self.time_cfg, status):
            self.subject_hint.set(f"⚠️ 重复登记：{name_value}({stu_id}) {subject_value} 今日已登记")
            self.scan_var.set("")
            self.scan_entry.focus_set()
            # 唯一键拦下重复登记，弹窗提醒
            messagebox.showwarning("重复记录", f"重复记录！{name_value}({stu_id})今日「{subject_value}」已登记，不能重复录入。")
            return

        self.refresh_records_table()
        self.subject_hint.set(f"✅ 登记成功：{name_value}({stu_id}) {subject_value} 状态：{status}")
        # 清空输入框，焦点回到扫码框，方便连续扫码
        self.stu_id_var.set("")
        self.stu_name_var.set("")
        self.scan_var.set("")
        self.scan_entry.focus_set()

    def generate_qr_code(self):
        # 生成二维码：码里只有学号、姓名、科目，不带日期（打印一次能用一学期）
        stu_id_text = self.stu_id_var.get().strip()
        name_value = self.stu_name_var.get().strip()
        subject_value = self.subject_var.get().strip()
        if not stu_id_text or not name_value or not subject_value:
            messagebox.showwarning("提示", "请先填写学号、姓名和科目")
            return
        try:
            stu_id = int(stu_id_text)
        except ValueError:
            messagebox.showwarning("提示", "学号必须为数字")
            return

        if qrcode is None or Image is None:
            messagebox.showwarning(
                "缺少可选库",
                "生成二维码需要 qrcode 和 Pillow 两个库（装不上也不影响登记、查询、统计）。\n\n"
                f"命令行执行：{sys.executable} -m pip install qrcode Pillow\n\n"
                f"详细原因：{QRCODE_IMPORT_ERROR or PIL_IMPORT_ERROR}"
            )
            return

        save_path = make_qr_image(stu_id, name_value, subject_value)
        if save_path is None:
            messagebox.showwarning("提示", "二维码生成失败，请检查 qrcode / Pillow 是否安装")
            return

        popup = tk.Toplevel(self.root)
        popup.title(f"{name_value} 二维码")
        popup.geometry("260x300")
        image = Image.open(save_path)
        image = image.resize((220, 220), Image.Resampling.LANCZOS)
        photo = ImageTk.PhotoImage(image)
        label = ttk.Label(popup, image=photo)
        label.image = photo
        label.pack(padx=10, pady=10)
        ttk.Label(popup, text=f"{name_value}({stu_id}) {subject_value}", justify="center").pack(pady=(0, 10))
        popup.transient(self.root)
        popup.grab_set()
        messagebox.showinfo("成功", f"二维码已保存到：\n{save_path}")

    def add_record_from_form(self):
        # 表单录入：将页面中的学号、姓名、科目写入数据列表并保存。
        # 日期和提交时间不可编辑，登记时刷新为系统当前值，保证数据准确。
        self.date_var.set(format_date_display(get_today_str()))
        self.submit_time_var.set(get_now_time_str())
        stu_id_text = self.stu_id_var.get().strip()
        name_value = self.stu_name_var.get().strip()
        subject_value = self.subject_var.get().strip()
        submit_time = self.submit_time_var.get().strip()
        if not stu_id_text or not name_value or not subject_value:
            messagebox.showwarning("提示", "请完整填写学号、姓名和科目")
            return
        try:
            stu_id = int(stu_id_text)
        except ValueError:
            messagebox.showwarning("提示", "学号必须为数字")
            return
        normalized_date = normalize_date_input(self.date_var.get())
        status = determine_status(submit_time, subject_value, self.time_cfg)
        if not add_record(normalized_date, stu_id, name_value, subject_value, submit_time, self.time_cfg, status):
            messagebox.showwarning("提示", "重复记录！该学生今日此科目已登记，不能重复录入。")
            return
        self.refresh_records_table()
        # 登记成功不弹窗，直接在提示栏显示结果，并清空学号姓名便于连续扫码
        self.subject_hint.set(f"✅ 登记成功：{name_value}({stu_id}) {subject_value} 状态：{status}")
        self.stu_id_var.set("")
        self.stu_name_var.set("")
        self.scan_var.set("")

    def refresh_records_table(self):
        for row in self.record_table.get_children():
            self.record_table.delete(row)
        for record in allData:
            self.record_table.insert("", "end", values=(
                format_date_display(record["date"]),
                record["stuId"],
                record["stuName"],
                record["subject"],
                record["status"],
                record["submit_time"]
            ))

    def save_class_total(self):
        try:
            new_total = int(self.class_total_var.get())
            save_config(new_total)
            self.class_total = new_total
            messagebox.showinfo("成功", f"已保存班级总人数：{new_total}")
        except ValueError:
            messagebox.showwarning("提示", "班级总人数必须为数字")

    def save_time_settings(self):
        for subject in ["语文", "数学", "英语"]:
            due_value = self.time_entry_vars[subject]["due"].get().strip()
            deadline_value = self.time_entry_vars[subject]["deadline"].get().strip()
            if not is_valid_time(due_value) or not is_valid_time(deadline_value):
                messagebox.showwarning("提示", f"{subject}的时间格式不对（应为 0:00—23:59 的 HH:MM），没有保存")
                return
            self.time_cfg[subject] = {"due": due_value, "deadline": deadline_value}
        save_time_config(self.time_cfg)
        self.update_subject_hint()
        messagebox.showinfo("成功", "各科应交时间和截止时间已保存")

    def _switch_query_columns(self, columns, headers):
        """切换查询表格列，避免查漏/查询/统计三种视图列头错位。"""
        self.query_table["columns"] = columns
        for col, text in zip(columns, headers):
            self.query_table.heading(col, text=text)
            self.query_table.column(col, width=150, anchor="center")

    def query_student_gui(self):
        """按日期查询当天全部记录和当日晚交/超时次数。"""
        query_date = self.query_id_var.get().strip()
        self._switch_query_columns(
            ("date", "subject", "submit_time", "status"),
            ("日期", "科目", "提交时间", "状态"),
        )
        for row in self.query_table.get_children():
            self.query_table.delete(row)
        if not query_date:
            self.summary_var.set("请输入日期进行查询")
            return

        normalized_date = normalize_date_input(query_date)
        recs = [r for r in allData if r["date"] == normalized_date]
        if not recs:
            self.summary_var.set("没有找到该日期记录")
            return

        late_count = 0
        for r in recs:
            if r["status"] in LATE_STATUS_SET:
                late_count += 1
            self.query_table.insert("", "end", values=(
                format_date_display(r["date"]), r["subject"], r["submit_time"], r["status"]
            ))
        self.summary_var.set(f"已查询到 {len(recs)} 条记录，当日晚交/超时次数：{late_count}")

    def query_person_gui(self):
        """按学号查个人：这个同学一共晚交过几次。"""
        text = self.query_id_var.get().strip()
        self._switch_query_columns(
            ("date", "subject", "submit_time", "status"),
            ("日期", "科目", "提交时间", "状态"),
        )
        for row in self.query_table.get_children():
            self.query_table.delete(row)
        try:
            sid = int(text)
        except ValueError:
            self.summary_var.set("查个人请输入数字学号")
            return
        recs, late = calc_person_late(sid)
        if not recs:
            self.summary_var.set(f"学号 {sid} 没有找到记录")
            return
        for r in recs:
            self.query_table.insert("", "end", values=(
                format_date_display(r["date"]), r["subject"], r["submit_time"], r["status"]
            ))
        self.summary_var.set(f"学号 {sid} 共 {len(recs)} 条记录，累计晚交/超时 {late} 次")

    def check_missing_gui(self):
        """查漏：三科分别列出已录几人、还差几人未录入。"""
        query_date = self.query_id_var.get().strip()
        if not query_date:
            self.summary_var.set("请输入日期后再查漏")
            return
        normalized_date = normalize_date_input(query_date)

        # 查漏时切换表格列，展示未录入学生的学号和姓名
        for col in self.query_table["columns"]:
            self.query_table.heading(col, text="")
        missing_columns = ("stuId", "stuName", "subject", "remark")
        self.query_table["columns"] = missing_columns
        for col, text in zip(missing_columns, ("学号", "姓名", "科目", "备注")):
            self.query_table.heading(col, text=text)
            self.query_table.column(col, width=150, anchor="center")

        for row in self.query_table.get_children():
            self.query_table.delete(row)

        roster, roster_from_file = load_student_roster()
        # 关键：无论名单文件有没有，都按 1~班级总人数 补齐完整学号，避免"只录了12人就误报全部到齐"。
        id_to_name = {sid: name for sid, name in roster}
        full_roster = []
        for sid in range(1, self.class_total + 1):
            name = id_to_name.get(sid)
            if not name:
                name = "未登记姓名"
            full_roster.append((sid, name))
        roster_incomplete = (not roster_from_file) or (len(id_to_name) < self.class_total)

        total_missing = 0
        for subject in ["语文", "数学", "英语"]:
            count = len({r["stuId"] for r in allData if r["date"] == normalized_date and r["subject"] == subject})
            miss = self.class_total - count
            total_missing += max(miss, 0)
            missing_list = get_missing_students(normalized_date, subject, full_roster)
            if miss <= 0:
                self.query_table.insert("", "end", values=("-", "-", subject, f"已录 {count} 人，全部到齐"))
            else:
                # 把未登记姓名的学生单独统计、方便一眼看出哪些需要补名单
                unnamed = [sid for sid, name in missing_list if name == "未登记姓名"]
                named = [(sid, name) for sid, name in missing_list if name != "未登记姓名"]
                preview_parts = []
                if named:
                    names_preview = "、".join(f"{sid}{name}" for sid, name in named[:8])
                    if len(named) > 8:
                        names_preview += f" 等{len(named)}人"
                    preview_parts.append(names_preview)
                if unnamed:
                    preview_parts.append(f"另有{len(unnamed)}个学号未登记姓名")
                self.query_table.insert("", "end", values=("-", "-", subject,
                                                          f"已录 {count} 人，缺 {miss} 人：{'，'.join(preview_parts)}"))
                for sid, name in missing_list:
                    remark = "未录入" if name != "未登记姓名" else "未录入（姓名未登记）"
                    self.query_table.insert("", "end", values=(sid, name, subject, remark))

        tip = ""
        if roster_incomplete:
            tip = f"（提示：未找到完整名单文件或名单人数不足 {self.class_total}，未登记姓名的学号已按 1~{self.class_total} 自动补齐，请在 {ROSTER_FILE} 中按「学号|姓名」补全全班名单）"
        self.summary_var.set(
            f"漏记检查：{format_date_display(normalized_date)}，班级总人数 {self.class_total}，"
            f"三科共缺 {total_missing} 人次 {tip}".strip()
        )

    def stat_class_gui(self):
        """三科统计：语文、数学、英语各晚交多少次，哪科最该管。"""
        self._switch_query_columns(
            ("scope", "subject", "count", "remark"),
            ("范围", "科目", "次数", "备注"),
        )
        subj_late, worst = calc_subject_late()
        for row in self.query_table.get_children():
            self.query_table.delete(row)
        for subject, count in subj_late.items():
            self.query_table.insert("", "end", values=("统计", subject, f"{count} 次", "晚交/超时"))
        self.summary_var.set(f"三科统计：{worst}最多，晚交/超时共 {subj_late[worst]} 次")

    def export_csv(self):
        # 导出所有作业登记记录为标准CSV文件，支持Excel直接打开
        if not allData:
            messagebox.showwarning("提示", "当前没有任何记录可导出")
            return
        default_filename = f"作业登记_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        file_path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV文件", "*.csv"), ("所有文件", "*.*")],
            initialfile=default_filename,
            title="导出为CSV文件"
        )
        if not file_path:
            return
        try:
            # 使用utf-8-sig编码，添加BOM头确保Excel打开中文不乱码
            with open(file_path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["日期", "学号", "姓名", "科目", "状态", "提交时间"])
                for r in allData:
                    writer.writerow([
                        format_date_display(r["date"]),
                        r["stuId"],
                        r["stuName"],
                        r["subject"],
                        r["status"],
                        r["submit_time"]
                    ])
            messagebox.showinfo("导出成功", f"共导出 {len(allData)} 条记录\n保存至：\n{file_path}")
        except Exception as e:
            messagebox.showerror("导出失败", f"导出时发生错误：\n{str(e)}")


# ======================= 启动 =======================

def init_default_files():
    """启动时检查四个关键文件是否存在，缺失则自动创建并写入默认内容/模板。

    - class_config.txt：默认 48
    - homework_data.txt：空文件（留作数据存储）
    - time_config.txt：三科默认应交/截止时间
    - student_roster.txt：写好表头注释，方便用户直接编辑
    """
    created = []

    # 1. 班级总人数配置
    if not os.path.exists(CLASS_CONFIG_FILE):
        try:
            with open(CLASS_CONFIG_FILE, "w", encoding="utf-8") as f:
                f.write("48\n")
            created.append(CLASS_CONFIG_FILE)
        except Exception as e:
            print(f"创建 {CLASS_CONFIG_FILE} 失败：{e}")

    # 2. 作业数据文件
    if not os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "w", encoding="utf-8", newline="") as f:
                pass  # 空文件即可，后续由 save_all_data 写入
            created.append(DATA_FILE)
        except Exception as e:
            print(f"创建 {DATA_FILE} 失败：{e}")

    # 3. 时间配置
    if not os.path.exists(TIME_CONFIG_FILE):
        try:
            save_time_config(default_time_cfg())
            created.append(TIME_CONFIG_FILE)
        except Exception as e:
            print(f"创建 {TIME_CONFIG_FILE} 失败：{e}")

    # 4. 学生名单
    if not os.path.exists(ROSTER_FILE):
        try:
            with open(ROSTER_FILE, "w", encoding="utf-8") as f:
                f.write("# 班级学生名单，每行格式：学号|姓名（也可用英文逗号或空格分隔）\n")
                f.write("# 示例：\n")
                f.write("# 1|张三\n")
                f.write("# 2|李四\n")
                f.write("# 请在下面补充全班学生（以 # 开头的行是注释，不会被读取）\n")
            created.append(ROSTER_FILE)
        except Exception as e:
            print(f"创建 {ROSTER_FILE} 失败：{e}")

    if created:
        print("启动时已自动创建缺失文件：" + "、".join(created))
    return created


def main():
    # 启动时自动补齐缺失的配置/数据文件，避免用户第一次运行就因缺文件报错
    init_default_files()

    # 教室电脑没有图形界面时走命令行菜单版
    if "--cli" in sys.argv:
        run_cli()
        return

    if Image is None or ImageTk is None:
        # 缺 Pillow 只影响二维码，不能让整个程序起不来——降级继续跑，生成二维码时再提醒
        pass

    load_data()
    root = tk.Tk()
    app = HomeworkTrackerApp(root)
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.mainloop()


if __name__ == "__main__":
    main()
