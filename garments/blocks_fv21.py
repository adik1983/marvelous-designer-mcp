"""FV2.1 mannequin arrangement points in native list order (index = position).

Read live with md_arrangement_list on MD 2026.1.219 (evidence/live/tshirt-219b-02-arrangements.json,
identical in jacket-219a/jacket-v3k). Indices are local to that avatar scene: another avatar needs its own
map (pass it to draft(..., arrangement_points=...)).
"""

FV21_ARRANGEMENT_NAMES = (
    "Arm_Back_1_L", "Arm_Back_1_R", "Arm_Back_2_L", "Arm_Back_2_R", "Arm_Back_3_L", "Arm_Back_3_R",
    "Arm_Front_1_L", "Arm_Front_1_R", "Arm_Front_2_L", "Arm_Front_2_R", "Arm_Front_3_L", "Arm_Front_3_R",
    "Arm_Inside_1_L", "Arm_Inside_1_R", "Arm_Inside_2_L", "Arm_Inside_2_R", "Arm_Inside_3_L", "Arm_Inside_3_R",
    "Arm_Outside_1_L", "Arm_Outside_1_R", "Arm_Outside_2_L", "Arm_Outside_2_R", "Arm_Outside_3_L", "Arm_Outside_3_R",
    "Wrist_Back_L", "Wrist_Back_R", "Wrist_Front_L", "Wrist_Front_R", "Wrist_Inside_L", "Wrist_Inside_R",
    "Wrist_Outside_L", "Wrist_Outside_R", "Body_Back_1_L", "Body_Back_1_R", "Body_Back_2_L", "Body_Back_2_R",
    "Body_Back_3_L", "Body_Back_3_R", "Body_Back_4_L", "Body_Back_4_R", "Body_Back_5_L", "Body_Back_5_R",
    "Body_Back_Center_1", "Body_Back_Center_2", "Body_Back_Center_3", "Body_Back_Waist", "Body_Back_Center_5", "Body_Back_Side_R",
    "Body_Back_Side_L", "Body_Front_1_L", "Body_Front_1_R", "Body_Front_2_L", "Body_Front_2_R", "Body_Front_3_L",
    "Body_Front_3_R", "Body_Front_4_L", "Body_Front_4_R", "Body_Front_5_L", "Body_Front_5_R", "Body_Front_Center_1",
    "Body_Front_Center_2", "Body_Front_Center_3", "Body_Front_Waist", "Body_Front_Center_5", "Body_Side_R", "Body_Side_L",
    "Body_Waist_L", "Body_Waist_R", "Shoulder_L", "Shoulder_R", "Head", "Head_L",
    "Head_R", "Head_Top_Back", "Head_Top_Center", "Head_Top_Front", "Neck_Back", "Neck_Collar",
    "Neck_Front", "Neck_L", "Neck_R", "Leg_Calf_Front_L", "Leg_Calf_Front_R", "Leg_Front_L",
    "Leg_Front_R", "Leg_Calf_Back_L", "Leg_Calf_Back_R", "Leg_Back_L", "Leg_Back_R", "Leg_Outside_1_L",
    "Leg_Outside_1_R", "Leg_Outside_2_L", "Leg_Outside_2_R", "Leg_Outside_3_L", "Leg_Outside_3_R", "Leg_Skirt_Front",
    "Leg_Skirt_Front_L", "Leg_Skirt_Front_R", "Leg_Skirt_Back", "Leg_Skirt_Back_L", "Leg_Skirt_Back_R", "Ankle_Back_L",
    "Ankle_Back_R", "Ankle_Front_L", "Ankle_Front_R", "Ankle_Outside_L", "Ankle_Outside_R", "Ankle_Inside_L",
    "Ankle_Inside_R", "Head_Front",
)

FV21_ARRANGEMENT_POINTS = {name: index for index, name in enumerate(FV21_ARRANGEMENT_NAMES)}
