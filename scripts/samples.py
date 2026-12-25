import json
import os
import random
import sys
import time
import uuid

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas


def uid():
    return uuid.uuid4().hex


def random_number():
    return random.randint(100000, 999999)


def random_color():
    return (random.randint(60, 235), random.randint(60, 235), random.randint(60, 235))


def scaled_text_image(text, scale=8):
    # 保留 scale 参数兼容旧调用；Pillow 10.1+ 直接以 76px 默认字体绘制，避免像素化。
    font = ImageFont.load_default(size=76)
    tmp = ImageDraw.Draw(Image.new("L", (10, 10)))
    bbox = tmp.textbbox((0, 0), text, font=font)
    w = bbox[2] - bbox[0]
    h = bbox[3] - bbox[1]
    img = Image.new("L", (max(w, 1), max(h, 1)), 0)
    d = ImageDraw.Draw(img)
    d.text((-bbox[0], -bbox[1]), text, fill=255, font=font)
    return img


def make_card(path, number):
    size = 480
    img = Image.new("RGB", (size, size), "white")
    d = ImageDraw.Draw(img)
    cell, gap = 96, 4
    for y in range(0, size, cell):
        for x in range(0, size, cell):
            d.rectangle([x + gap, y + gap, x + cell - gap, y + cell - gap], fill=random_color())

    box_w, box_h = 340, 120
    bx, by = (size - box_w) // 2, (size - box_h) // 2
    d.rectangle([bx, by, bx + box_w, by + box_h], fill="white", outline="black", width=3)

    text_img = scaled_text_image(str(number), scale=8)
    black = Image.new("RGB", text_img.size, "white")
    black.paste((0, 0, 0), mask=text_img)
    img.paste(black, (bx + (box_w - text_img.width) // 2, by + (box_h - text_img.height) // 2))
    img.save(path)


def make_sheet(path, number):
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    c = canvas.Canvas(path, pagesize=A4)
    c.setFont("STSong-Light", 22)
    c.drawString(72, 780, "合成验收样本（文本可提取）")
    c.drawString(72, 748, "随机编号  " + str(number))
    c.drawString(72, 716, "这是用于验证中文文本提取的段落。")
    c.drawString(72, 688, "本页只含合成数据。")
    c.save()


def make_text(path):
    size = 1024 * 1024
    line = b"0123456789" * 6 + b"abc" + b"\n"  # 64 bytes
    data = line * (size // len(line))  # 16384 * 64 = 1 MiB
    assert len(data) == size
    with open(path, "wb") as f:
        f.write(data)


def assistant_node(node_id, create_time, text, parent):
    return {
        "id": node_id,
        "message": {
            "id": node_id,
            "author": {"role": "assistant", "name": None, "metadata": {}},
            "create_time": float(create_time),
            "update_time": None,
            "content": {"content_type": "text", "parts": [text]},
            "status": "finished_successfully",
            "end_turn": True,
            "weight": 1.0,
            "metadata": {"message_type": "next", "model_slug": "gpt-4o"},
            "recipient": "all",
        },
        "parent": parent,
        "children": [],
    }


def conv_wrapper(conv_id, title, mapping, current_node, create_time, update_time):
    return {
        "id": conv_id,
        "title": title,
        "create_time": create_time,
        "update_time": update_time,
        "mapping": mapping,
        "moderation_results": [],
        "current_node": current_node,
        "plugin_ids": None,
        "conversation_id": conv_id,
        "conversation_template_id": None,
        "gizmo_id": None,
        "is_archived": False,
        "is_starred": None,
        "safe_urls": [],
        "default_model_slug": "gpt-4o",
        "conversation_origin": None,
        "voice": None,
        "async_status": None,
        "disabled_tool_ids": [],
    }


def make_conversation_with_branches():
    base = time.time()
    conv_id = uid()
    root_id = uid()
    user_id = uid()
    a1_id = uid()
    a2_id = uid()

    mapping = {
        root_id: {"id": root_id, "message": None, "parent": None, "children": [user_id]},
        user_id: {
            "id": user_id,
            "message": {
                "id": user_id,
                "author": {"role": "user", "name": None, "metadata": {}},
                "create_time": float(base),
                "update_time": None,
                "content": {
                    "content_type": "text",
                    "parts": ["周末想带家人去公园走走，请给我两个建议。"],
                },
                "status": "finished_successfully",
                "end_turn": True,
                "weight": 1.0,
                "metadata": {},
                "recipient": "all",
            },
            "parent": root_id,
            "children": [a1_id, a2_id],
        },
    }
    mapping[a1_id] = assistant_node(a1_id, base + 1, "建议一，上午去玄武湖，湖边步道人少，适合推婴儿车散步。", user_id)
    mapping[a2_id] = assistant_node(a2_id, base + 2, "建议二，下午去绿博园，草坪开阔，适合野餐和拍照。", user_id)

    return conv_wrapper(conv_id, "周末出行建议（合成）", mapping, a2_id, float(base), float(base + 2))


def make_conversation_image_only():
    base = time.time()
    conv_id = uid()
    root_id = uid()
    user_id = uid()

    mapping = {
        root_id: {"id": root_id, "message": None, "parent": None, "children": [user_id]},
        user_id: {
            "id": user_id,
            "message": {
                "id": user_id,
                "author": {"role": "user", "name": None, "metadata": {}},
                "create_time": float(base),
                "update_time": None,
                "content": {
                    "content_type": "multimodal_text",
                    "parts": [
                        {
                            "content_type": "image_asset_pointer",
                            "asset_pointer": "file-service://file-" + uid(),
                            "size_bytes": 102400,
                            "width": 512,
                            "height": 512,
                            "fovea": None,
                            "metadata": {
                                "dalle": None,
                                "gizmo": None,
                                "emcs_placeholder": None,
                                "synthetic_image_placeholder": None,
                            },
                        }
                    ],
                },
                "status": "finished_successfully",
                "end_turn": True,
                "weight": 1.0,
                "metadata": {},
                "recipient": "all",
            },
            "parent": root_id,
            "children": [],
        },
    }

    return conv_wrapper(conv_id, "纯图片消息（合成）", mapping, user_id, float(base), float(base))


def make_conversations(path):
    conversations = [
        make_conversation_with_branches(),
        make_conversation_image_only(),
    ]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(conversations, f, ensure_ascii=False, indent=2)


def main():
    out_dir = "samples"
    if os.path.exists(out_dir):
        print("错误：目录已存在，拒绝覆盖：" + out_dir)
        sys.exit(1)
    os.mkdir(out_dir)

    card_number = random_number()
    sheet_number = random_number()
    while sheet_number == card_number:
        sheet_number = random_number()

    make_card(os.path.join(out_dir, "card.png"), card_number)
    make_sheet(os.path.join(out_dir, "sheet.pdf"), sheet_number)
    make_text(os.path.join(out_dir, "one-mib.txt"))
    make_conversations(os.path.join(out_dir, "conversations.json"))

    memory_preference = "我喜欢的测试花名是薄荷" + uid()[:8]
    expected = {
        "card_number": str(card_number),
        "sheet_number": str(sheet_number),
        "memory_preference": memory_preference,
    }
    with open(os.path.join(out_dir, "expected.json"), "w", encoding="utf-8") as f:
        json.dump(expected, f, ensure_ascii=False, indent=2)

    print("已生成 samples 目录及全部验收样本文件。")


if __name__ == "__main__":
    main()
