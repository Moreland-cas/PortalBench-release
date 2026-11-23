"""Whitelist of manual live tests exposed by the local web panel."""

from __future__ import annotations

from pbench.profile import profile_value


TESTS = {
    "read_pose": {
        "label": "读取玩家姿态",
        "group": "只读检查",
        "risk": "safe",
        "script": "high_level/test_read_player_pose.py",
        "description": "读取并打印当前玩家位置、视角和方向向量。",
        "params": [],
    },
    "project_boxes": {
        "label": "投影可见实体框",
        "group": "只读检查",
        "risk": "safe",
        "script": "high_level/test_project_visible_entity_boxes.py",
        "description": "查询可见实体并保存带 3D 框的当前画面。",
        "params": [
            {"name": "width", "flag": "--width", "type": "int", "default": 1280, "label": "宽"},
            {"name": "height", "flag": "--height", "type": "int", "default": 720, "label": "高"},
        ],
    },
    "turn_view": {
        "label": "转动视角",
        "group": "视角与微调",
        "risk": "motion",
        "script": "high_level/test_turn_view.py",
        "description": "闭环转动指定角度。",
        "params": [
            {"name": "direction", "type": "choice", "choices": ["left", "right", "up", "down"], "default": "left", "label": "方向"},
            {"name": "degrees", "type": "float", "default": 30, "label": "角度"},
        ],
    },
    "level_view": {
        "label": "校平俯仰角",
        "group": "视角与微调",
        "risk": "motion",
        "script": "high_level/test_level_view.py",
        "description": "闭环将俯仰角恢复到水平,同时保持当前水平朝向。",
        "params": [],
    },
    "crouch": {
        "label": "蹲伏一段时间",
        "group": "移动",
        "risk": "movement",
        "script": "high_level/test_crouch_for_duration.py",
        "description": "按住 Ctrl 指定秒数后释放。",
        "params": [
            {"name": "duration", "flag": "--duration", "type": "float", "default": 2, "label": "秒数"},
        ],
    },
    "move_to": {
        "label": "移动到世界坐标区域",
        "group": "移动",
        "risk": "movement",
        "script": "high_level/test_move_to_world_point.py",
        "description": "自动调整视角并移动到 X/Y/Z 周围的容差区域。",
        "params": [
            {"name": "x", "type": "float", "default": 0, "label": "X"},
            {"name": "y", "type": "float", "default": 0, "label": "Y"},
            {"name": "z", "type": "float", "default": 0, "label": "Z"},
            {"name": "tolerance", "flag": "--tolerance", "type": "float", "default": 48, "label": "容差半径"},
            {"name": "timeout", "flag": "--timeout", "type": "float", "default": profile_value("control", "move_approach_timeout_s"), "label": "超时秒数"},
        ],
    },
    "crouch_move": {
        "label": "蹲伏并朝坐标移动",
        "group": "移动",
        "risk": "movement",
        "script": "high_level/test_crouch_move_to_world_point.py",
        "description": "保持蹲伏并移动到 X/Y/Z 周围的容差区域。",
        "params": [
            {"name": "x", "type": "float", "default": 0, "label": "X"},
            {"name": "y", "type": "float", "default": 0, "label": "Y"},
            {"name": "z", "type": "float", "default": 0, "label": "Z"},
            {"name": "tolerance", "flag": "--tolerance", "type": "float", "default": 48, "label": "容差半径"},
            {"name": "timeout", "flag": "--timeout", "type": "float", "default": profile_value("control", "move_approach_timeout_s"), "label": "超时秒数"},
        ],
    },
    "navigate_image": {
        "label": "导航到图像点",
        "group": "移动",
        "risk": "movement",
        "script": "high_level/test_move_to_image_point.py",
        "description": "将归一化图像坐标投射到世界并走过去。",
        "image_point_selector": True,
        "params": [
            {"name": "u", "type": "float", "default": 0.5, "label": "U"},
            {"name": "v", "type": "float", "default": 0.5, "label": "V"},
            {"name": "tolerance", "flag": "--tolerance", "type": "float", "default": 48, "label": "容差半径"},
            {"name": "timeout", "flag": "--timeout", "type": "float", "default": profile_value("control", "move_approach_timeout_s"), "label": "超时"},
        ],
    },
    "aim_image": {
        "label": "瞄准图像点",
        "group": "视角与微调",
        "risk": "motion",
        "script": "high_level/test_aim_at_image_point.py",
        "description": "将归一化图像坐标投射到世界并闭环瞄准。",
        "image_point_selector": True,
        "params": [
            {"name": "u", "type": "float", "default": 0.5, "label": "U"},
            {"name": "v", "type": "float", "default": 0.5, "label": "V"},
        ],
    },
    "portal_by_color": {
        "label": "穿过指定颜色传送门",
        "group": "场景交互",
        "risk": "world",
        "script": "high_level/test_traverse_portal.py",
        "description": "从蓝色或橙色传送门进入;要求两种颜色的门都已存在。",
        "params": [
            {"name": "color", "type": "choice", "choices": ["blue", "orange"], "default": "blue", "label": "入口颜色"},
        ],
    },
    "portal_traversable": {
        "label": "检测传送门可穿越性",
        "group": "场景交互",
        "risk": "world",
        "script": "high_level/test_is_portal_traversable.py",
        "description": "使用一次性 detector 判断指定颜色的门是否属于有效可穿越门对,并显示清理后的 detector handle。",
        "params": [
            {"name": "color", "type": "choice", "choices": ["blue", "orange"], "default": "blue", "label": "传送门颜色"},
            {"name": "timeout", "flag": "--timeout", "type": "float", "default": 0.5, "label": "超时秒数"},
        ],
    },
    "pickup_cube": {
        "label": "拾取方块",
        "group": "实体操作",
        "risk": "world",
        "script": "high_level/test_pickup_cube.py",
        "description": "按 targetname 或 entity_index 拾取方块。",
        "params": [
            {"name": "targetname", "flag": "--targetname", "type": "str", "default": "", "label": "Target name", "optional": True},
            {"name": "entity_index", "flag": "--entity-index", "type": "int", "default": "", "label": "Entity index", "optional": True},
        ],
    },
    "place_cube": {
        "label": "把方块放到按钮",
        "group": "实体操作",
        "risk": "world",
        "script": "high_level/test_place_held_cube_on_button.py",
        "description": "玩家需已持有方块,按身份选择地板按钮。",
        "params": [
            {"name": "targetname", "flag": "--targetname", "type": "str", "default": "", "label": "Target name", "optional": True},
            {"name": "entity_index", "flag": "--entity-index", "type": "int", "default": "", "label": "Entity index", "optional": True},
        ],
    },
    "pickup_turret": {
        "label": "拾取炮塔",
        "group": "实体操作",
        "risk": "world",
        "script": "high_level/test_pickup_turret.py",
        "description": "玩家应先站到炮塔后侧。",
        "params": [
            {"name": "targetname", "flag": "--targetname", "type": "str", "default": "", "label": "Target name", "optional": True},
            {"name": "entity_index", "flag": "--entity-index", "type": "int", "default": "", "label": "Entity index", "optional": True},
        ],
    },
    "drop_turret_from_height": {
        "label": "处理已拾取炮塔",
        "group": "实体操作",
        "risk": "world",
        "script": "high_level/test_drop_turret_from_height.py",
        "description": "抬头看向天花板后松开手上炮塔使其坠落摔毁,随后恢复水平视角。",
        "params": [],
    },
}


__all__ = ["TESTS"]
