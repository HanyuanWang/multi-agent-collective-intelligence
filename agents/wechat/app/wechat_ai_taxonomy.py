"""Versioned company classification based on evidenced products and customers."""

from pathlib import Path as _Path
import importlib.util as _util
_path = _Path(__file__).resolve().parents[1] / 'shared_company_taxonomy.py'
_spec = _util.spec_from_file_location('yanxu_profile_shared_taxonomy', _path)
_shared = _util.module_from_spec(_spec)
_spec.loader.exec_module(_shared)
VERSION = _shared.PROFILE_VERSION
LABELS = dict(_shared.PROFILE_SECTORS)
PARENTS = dict(_shared.PROFILE_PARENTS)

CLASSIFICATION_RULES = """
依据原文披露的主要对外产品、实际主营业务、购买价值和应用场景分类。
早期无收入企业依据明确的核心产品及商业化方向。每家公司仅一个主分类。
A1 AI芯片、服务器、专用计算硬件和算力设施。
A2 训练数据、标注、训练部署推理软件、评测监控和AI Coding开发工具。
B1 以自主研发训练通用基础模型或提供通用基础模型API为主营。
调用或微调第三方模型不足以支持B1。
B2 跨行业通用Agent构建编排、Harness、执行平台及自进化系统。
C1 物理机器人及其智能能力，包括VLA、感知控制和机器人操作系统。
C2 服务科学研究、实验和发现的AI，包括制药、蛋白质设计及材料发现。
C3 特定行业AI，包括临床医疗、金融投研Agent、法律、教育和工业AI。
C4 跨行业企业办公、客服、营销、HR及管理业务软件。
C5 面向个人的助手、陪伴、内容创作、生产力、娱乐和生活应用。
先判定产品及客户，禁止以名称、标题或关键词频率分类。
证据不足或业务冲突时primary_sector为null，状态PRIMARY_SECTOR_PENDING。
""".strip()


def parent_sector(primary_sector):
    if primary_sector is None:
        return None
    if primary_sector not in LABELS:
        raise ValueError("Unknown YX-AI-1.0 primary sector")
    return primary_sector[0]
