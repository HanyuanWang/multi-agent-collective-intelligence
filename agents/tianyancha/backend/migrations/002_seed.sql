--
-- PostgreSQL database dump
--

-- Dumped from database version 18.6
-- Dumped by pg_dump version 18.6

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SET search_path = public;
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Data for Name: sector_taxonomy_versions; Type: TABLE DATA; Schema: public; Owner: -
--

INSERT INTO public.sector_taxonomy_versions VALUES ('YX-AI-1.0', '研序 AI 企业互斥主赛道分类', '3 个一级类别、9 个二级主类别。每家企业只归入一个二级类别；依据主营业务与核心产品，不依据公司名或所用技术。', '{"rules": {"priority": ["主要对外销售的产品或服务", "实际主营业务", "客户购买的核心价值", "主要技术应用场景", "早期企业无收入时的核心产品与商业化方向"], "forbidden": "不得依据企业所用AI技术或公司名称定类", "single_value": true, "pending_status": "PRIMARY_SECTOR_PENDING"}, "levels": [{"code": "A", "name": "AI基础支撑层"}, {"code": "B", "name": "AI核心技术与平台层"}, {"code": "C", "name": "AI产品与应用层"}], "sectors": [{"code": "A1", "name": "AI算力与硬件基础设施", "parent": "A", "excludes": ["机器人整机", "纯软件开发平台"], "includes": ["AI芯片", "推理芯片", "AI专用计算硬件", "算力服务器", "AI加速设备", "面向AI训练与推理的硬件基础设施"], "parent_name": "AI基础支撑层"}, {"code": "A2", "name": "AI数据与开发基础设施", "parent": "A", "excludes": ["面向终端客户的具体业务应用"], "includes": ["AI训练数据服务", "数据标注与数据平台", "模型训练部署与推理软件服务", "AI开发框架", "AI Coding开发者工具", "模型工程工具", "评测监控及开发基础设施"], "parent_name": "AI基础支撑层"}, {"code": "B1", "name": "通用基础模型", "parent": "B", "excludes": ["仅使用或微调其他厂商模型的企业"], "includes": ["通用大语言模型", "通用多模态基础模型", "通用模型API平台", "跨行业基础模型能力"], "parent_name": "AI核心技术与平台层"}, {"code": "B2", "name": "通用Agent与自进化平台", "parent": "B", "excludes": ["仅面向特定行业或具体业务场景的Agent应用"], "includes": ["通用智能体平台", "通用Agent构建与编排平台", "Agent Harness", "RSI及模型自进化", "通用自动化任务执行平台", "自改进系统及通用智能体基础平台"], "parent_name": "AI核心技术与平台层"}, {"code": "C1", "name": "具身智能与机器人", "parent": "C", "excludes": ["非机器人形态的AI产品"], "includes": ["人形机器人", "具身智能机器人", "机器人VLA模型", "机器人操作与控制基础模型", "机器人自主决策系统", "具身感知与运动控制产品"], "parent_name": "AI产品与应用层"}, {"code": "C2", "name": "AI for Science", "parent": "C", "excludes": ["临床诊断与医院管理等医疗业务应用"], "includes": ["AI药物发现", "蛋白质设计", "材料科学AI", "科学计算", "自动化科学实验", "科研发现及科学智能体"], "parent_name": "AI产品与应用层"}, {"code": "C3", "name": "垂直行业AI", "parent": "C", "excludes": ["跨行业通用企业软件"], "includes": ["金融AI", "临床医疗AI", "教育AI", "法律AI", "工业AI", "农业AI", "其他特定行业AI解决方案"], "parent_name": "AI产品与应用层"}, {"code": "C4", "name": "通用企业级AI应用", "parent": "C", "excludes": ["开发者基础设施", "通用Agent构建平台"], "includes": ["通用企业办公AI", "AI客服", "企业营销AI", "HR与企业管理AI", "跨行业企业流程自动化", "面向多行业企业客户的通用业务AI软件"], "parent_name": "AI产品与应用层"}, {"code": "C5", "name": "消费级AI应用", "parent": "C", "excludes": ["主要向企业客户提供产品的应用"], "includes": ["面向个人用户的AI助手", "AI陪伴", "消费级AI内容创作", "个人生产力AI", "面向个人用户的AI娱乐与生活应用"], "parent_name": "AI产品与应用层"}], "version": "YX-AI-1.0"}', '2026-11-30 10:54:56.664+08', '2026-11-30 10:54:56.664+08') ON CONFLICT DO NOTHING;

--
-- Data for Name: venture_vc_agencies; Type: TABLE DATA; Schema: public; Owner: -
--

INSERT INTO public.venture_vc_agencies VALUES (10, '高榕创投', 'A', '["高榕创投", "高榕资本"]', '高榕创投', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-10', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (11, '祥峰投资', 'A', '["祥峰投资中国基金", "祥峰投资"]', '祥峰投资中国基金', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-11', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (12, '蓝驰创投', 'A', '["蓝驰创投"]', '蓝驰创投', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-12', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (13, '光速光合', 'A', '["光合创投", "光速光合", "光速中国"]', '光合创投', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-13', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (14, '金沙江创投', 'A', '["金沙江创投"]', '金沙江创投', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-14', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (15, '创新工场', 'A', '["创新工场"]', '创新工场', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-15', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (16, '中科创星', 'B', '["中科创星"]', '中科创星', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-16', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (17, '明势创投', 'B', '["明势创投", "明势资本"]', '明势创投', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-17', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (18, '峰瑞资本', 'B', '["峰瑞资本"]', '峰瑞资本', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-18', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (19, '英诺天使基金', 'B', '["英诺天使基金", "英诺天使"]', '英诺天使基金', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-19', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (20, '联想之星', 'B', '["联想之星"]', '联想之星', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-20', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (21, '元禾原点', 'B', '["元禾原点"]', '元禾原点', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-21', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (22, '险峰长青', 'B', '["险峰长青", "险峰旗云"]', '险峰长青', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-22', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (23, '梅花创投', 'B', '["梅花创投"]', '梅花创投', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-23', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (24, '线性资本', 'B', '["线性资本"]', '线性资本', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-24', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (25, '绿洲资本', 'B', '["绿洲资本"]', '绿洲资本', 'OK', '2026-12-02 11:11:45.263217+08', '天眼查机构库未收录该名称（多种变体均空）', true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-25', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (26, '锦秋基金', 'B', '["锦秋基金"]', '锦秋基金', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-26', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (27, '百度风投', 'B', '["百度风投", "BV百度风投"]', '百度风投', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-27', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (28, '奇绩创坛', 'B', '["奇绩创坛"]', '奇绩创坛', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-28', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (29, '北极光创投', 'B', '["北极光创投"]', '北极光创投', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-29', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (1, 'IDG资本', 'A', '["IDG资本"]', 'IDG资本', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-01', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (2, '启明创投', 'A', '["启明创投"]', '启明创投', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-02', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (3, '经纬创投', 'A', '["经纬创投"]', '经纬创投', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-03', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (4, '源码资本', 'A', '["源码资本"]', '源码资本', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-04', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (5, '真格基金', 'A', '["真格基金"]', '真格基金', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-05', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (6, '五源资本', 'A', '["五源资本"]', '五源资本', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-06', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (7, '顺为资本', 'A', '["顺为资本"]', '顺为资本', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-07', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (8, '高瓴创投', 'A', '["高瓴创投", "高瓴资本"]', '高瓴创投', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-08', 100, NULL, NULL) ON CONFLICT DO NOTHING;
INSERT INTO public.venture_vc_agencies VALUES (9, '君联资本', 'A', '["君联资本"]', '君联资本', 'OK', '2026-12-02 11:11:45.263217+08', NULL, true, '2026-11-26 13:28:19.715842+08', '2026-12-02 11:11:45.263217+08', 'vc-09', 100, NULL, NULL) ON CONFLICT DO NOTHING;

--
-- PostgreSQL database dump complete
--

