import React, { useState, useRef, useEffect } from 'react';
import { message as antdMessage } from 'antd';
import {
  ExperimentOutlined, FormatPainterOutlined,
  BookOutlined, ApartmentOutlined
} from '@ant-design/icons';
import axios from 'axios';
import ReviewWorkspace from './ReviewWorkspace';
import { getApiUrls } from './apiConfig';

// API 基址：开发环境走 src/setupProxy.js 同源代理，避免 https 页面请求 http 后端被拦截
const {
  UPLOAD_API_URL,
  CONVERT_API_URL,
  ORCHESTRATOR_API_URL,
  REFLECTION_API_URL,
  CITATION_AGENT_API_URL,
  EXPERIMENT_AGENT_API_URL,
  FORMAT_AGENT_API_URL,
  LOGIC_AGENT_API_URL,
} = getApiUrls();

const App = () => {
  const [message, messageContextHolder] = antdMessage.useMessage();
  const [paperContent, setPaperContent] = useState('');
  const [reviewResults, setReviewResults] = useState(null);
  const [loading, setLoading] = useState(false);
  const [converting, setConverting] = useState(false);
  const [uploadedFile, setUploadedFile] = useState(null);
  const [fileSize, setFileSize] = useState(0);
  const [reviewProgress, setReviewProgress] = useState(0);
  const [apiStatus, setApiStatus] = useState({
    upload: { status: 'unknown', message: '' },
    convert: { status: 'unknown', message: '' },
    orchestrator: { status: 'unknown', message: '' },
    reflection: { status: 'unknown', message: '' },
    citation: { status: 'unknown', message: '' },
    experiment: { status: 'unknown', message: '' },
    format: { status: 'unknown', message: '' },
    logic: { status: 'unknown', message: '' }
  });
  const [auditTaskId, setAuditTaskId] = useState(null);
  const [taskStatus, setTaskStatus] = useState(null);
  const [auditStatus, setAuditStatus] = useState('idle');
  const [auditSteps, setAuditSteps] = useState([]);
  const [auditProgress, setAuditProgress] = useState(0);
  const [selectedFile, setSelectedFile] = useState(null);
  const [reportDownloadLoading, setReportDownloadLoading] = useState(false);
  /** 是否在反思阶段整合审计问题，生成针对论文原文的导师评语 */
  const [enableMentorDialogue, setEnableMentorDialogue] = useState(true);
  /** 是否启用各审计组细则规则；关闭时为基本审阅（格式：布局+限块 LLM；逻辑：命题图速览；实验：仅大模型；文献：引用速览） */
  const [enableAuditRules, setEnableAuditRules] = useState(true);

  const pollIntervalRef = useRef(null);
  const fileInputRef = useRef(null);

  // 审计组配置
  const agentConfigs = {
    logic: {
      icon: <ApartmentOutlined style={{ color: '#1890ff' }} />,
      name: '逻辑审计组',
      description: '检查逻辑一致性、矛盾点、论证链条',
      groupId: 3,
      weight: 1.2
    },
    experiment: {
      icon: <ExperimentOutlined style={{ color: '#13c2c2' }} />,
      name: '实验数据审计组',
      description: '实验设计、数据显著性、结果可复现性',
      groupId: 5,
      weight: 1.1
    },
    format: {
      icon: <FormatPainterOutlined style={{ color: '#fa8c16' }} />,
      name: '格式审计组',
      description: '论文格式、图表编号、参考文献格式',
      groupId: 2,
      weight: 0.8
    },
    citation: {
      icon: <BookOutlined style={{ color: '#52c41a' }} />,
      name: '文献审计组',
      description: '参考文献验证、相关性、时效性',
      groupId: 6,
      weight: 1.0
    }
  };

  /** 与 orchestrator.agent_endpoints 顺序一致，保证矩阵始终展示 4 个审计组（含失败项） */
  const agentOrder = [
    { category: 'logic', agentName: 'logic_agent', groupId: 3 },
    { category: 'experiment', agentName: 'experiment_agent', groupId: 5 },
    { category: 'format', agentName: 'format_agent', groupId: 2 },
    { category: 'citation', agentName: 'citation_agent', groupId: 6 }
  ];

  // 检查API健康状态
  const checkApiHealth = async () => {
    setApiStatus({
      upload: { status: 'checking', message: '检查中...' },
      convert: { status: 'checking', message: '检查中...' },
      orchestrator: { status: 'checking', message: '检查中...' },
      reflection: { status: 'checking', message: '检查中...' },
      citation: { status: 'checking', message: '检查中...' },
      experiment: { status: 'checking', message: '检查中...' },
      format: { status: 'checking', message: '检查中...' },
      logic: { status: 'checking', message: '检查中...' }
    });

    const apis = [
      { key: 'upload', url: `${UPLOAD_API_URL}/health` },
      { key: 'convert', url: `${CONVERT_API_URL}/health` },
      { key: 'orchestrator', url: `${ORCHESTRATOR_API_URL}/health` },
      { key: 'reflection', url: `${REFLECTION_API_URL}/health` },
      { key: 'citation', url: `${CITATION_AGENT_API_URL}/health` },
      { key: 'experiment', url: `${EXPERIMENT_AGENT_API_URL}/health` },
      { key: 'format', url: `${FORMAT_AGENT_API_URL}/health` },
      { key: 'logic', url: `${LOGIC_AGENT_API_URL}/health` }
    ];

    for (const api of apis) {
      try {
        const response = await axios.get(api.url, {
          timeout: 20000,
          headers: { Accept: 'application/json' }
        });

        if (response.status === 200) {
          const reportedUnhealthy = response.data?.status === 'unhealthy';
          const failedComponent = Object.values(response.data?.components || {})
            .find((component) => component?.status === 'unhealthy');
          setApiStatus(prev => ({
            ...prev,
            [api.key]: {
              status: reportedUnhealthy ? 'unhealthy' : 'healthy',
              message: reportedUnhealthy ? '服务不可用' : `${api.key.toUpperCase()} API正常`,
              details: response.data,
              ...(reportedUnhealthy && { error: failedComponent?.error || response.data.error || '服务不可用' })
            }
          }));
        } else {
          throw new Error(`状态码: ${response.status}`);
        }
      } catch (error) {
        console.error(`API ${api.key} 检查失败:`, error);
        setApiStatus(prev => ({
          ...prev,
          [api.key]: {
            status: 'unhealthy',
            message: `${api.key.toUpperCase()} API连接失败`,
            error: error.message
          }
        }));
      }
    }
  };

  useEffect(() => {
    checkApiHealth();
    return () => {
      if (pollIntervalRef.current) {
        clearInterval(pollIntervalRef.current);
      }
    };
  }, []);

  // 上传PDF文件到上传API
  const uploadPDF = async (file) => {
    const formData = new FormData();
    formData.append('file', file);

    try {
      setLoading(true);

      const response = await axios.post(`${UPLOAD_API_URL}/upload`, formData, {
        headers: {
          'Content-Type': 'multipart/form-data',
        },
        onUploadProgress: (progressEvent) => {
          if (progressEvent.total) {
            const percent = Math.round((progressEvent.loaded * 100) / progressEvent.total);
            setReviewProgress(percent);
          }
        },
        timeout: 30000000,
      });

      if (response.data.success) {
        message.success('PDF上传成功！');
        return response.data;
      } else {
        throw new Error(response.data.error || '上传失败');
      }
    } catch (error) {
      console.error('上传失败:', error);

      let errorMessage = '上传失败';
      if (error.response) {
        errorMessage = error.response.data?.error || error.response.data?.detail || errorMessage;
      } else if (error.message) {
        errorMessage = error.message;
      }

      message.error(errorMessage);
      return null;
    } finally {
      setLoading(false);
      setReviewProgress(0);
    }
  };

  // 调用转换API转换PDF
  const convertPDF = async (uploadResult) => {
    if (!uploadResult) {
      message.warning('请先上传PDF文件');
      return null;
    }

    try {
      setConverting(true);
      setReviewProgress(0);

      console.log('📤 调用8002端口API进行PDF解析');

      // 调用8002端口的增强API
      const response = await axios.post(`${CONVERT_API_URL}/convert/from-path`, {
        file_path: uploadResult.file_path,
        config: {
          // lang_list: ["zh"],
          backend: "pipeline",
          formula_enable: false,
          table_enable: false
        }
      }, {
        timeout: 30000000,
        onUploadProgress: (progressEvent) => {
          if (progressEvent.total) {
            const percent = Math.round((progressEvent.loaded * 100) / progressEvent.total);
            setReviewProgress(Math.min(90, 20 + percent * 0.7));
          }
        }
      });

      console.log('✅ 8002端口API响应:', response.data);

      if (response.data.success) {
        setReviewProgress(100);
        message.success('PDF解析成功！');

        // 从正确的位置获取markdown内容
        const markdownContent = response.data.markdown ||
                               response.data.markdown_content ||
                               (response.data.files?.markdown?.content) ||
                               '';

        return {
          success: true,
          markdown: markdownContent,
          pageCount: response.data.markdown_length || 0,
          charCount: markdownContent.length,
          download_urls: response.data.download_urls,
          content_list: response.data.content_list || response.data.files?.content_list
        };
      } else {
        throw new Error(response.data.error || '解析失败');
      }
    } catch (error) {
      console.error('❌ PDF解析失败:', error);

      let errorMessage = 'PDF解析失败';
      if (error.response) {
        errorMessage = error.response.data?.error || error.response.data?.detail || errorMessage;
        console.error('错误详情:', error.response.data);
      } else if (error.message) {
        errorMessage = error.message;
      }

      message.error(`解析失败: ${errorMessage}`);
      return null;
    } finally {
      setConverting(false);
    }
  };

  // 完整流程：上传 + 转换
  const processPDFFile = async (file) => {
    setSelectedFile(file);

    // 1. 上传PDF到上传API
    const uploadResult = await uploadPDF(file);

    if (!uploadResult) {
      return null;
    }

    // 更新文件信息状态
    setUploadedFile(uploadResult.file_name);
    setFileSize(uploadResult.file_size);

    // 2. 调用PDF解析API
    const parseResult = await convertPDF(uploadResult);

    if (parseResult && parseResult.success) {
      // 设置Markdown内容
      setPaperContent(parseResult.markdown);

      // 返回完整结果
      return {
        upload: uploadResult,
        parse: parseResult,
        markdown: parseResult.markdown,
        pageCount: parseResult.page_count || 0,
        charCount: parseResult.total_chars || 0,
        content_list: parseResult.content_list
      };
    }

    return null;
  };

  const paperTitleFromUploadName = () => {
    const name = uploadedFile || 'paper';
    return name.replace(/\.(pdf|md)$/i, '').trim() || '未命名论文';
  };

  // 手动调用智能评阅（调度器）
  const startReview = async () => {
    if (!uploadedFile || !paperContent) {
      message.warning('请先上传并转换 PDF');
      return;
    }

    setLoading(true);
    setAuditStatus('pending');
    setReviewProgress(0);
    setAuditProgress(0);

    // 初始化审计步骤
    const steps = [
      { title: '提交评审任务', status: 'wait', description: '等待提交' },
      { title: '逻辑审计组', status: 'wait', description: '等待处理' },
      { title: '实验数据审计组', status: 'wait', description: '等待处理' },
      { title: '格式审计组', status: 'wait', description: '等待处理' },
      { title: '文献审计组', status: 'wait', description: '等待处理' },
      { title: '结果聚合', status: 'wait', description: '等待处理' }
    ];
    setAuditSteps(steps);

    try {
      // 1. 提交到调度器
      setAuditStatus('running');
      updateStepStatus(0, 'process', '正在提交到调度器...');

      const response = await axios.post(
        `${ORCHESTRATOR_API_URL}/api/v1/audit`,
        {
          title: paperTitleFromUploadName(),
          content: paperContent,
          config: {
            enable_mentor_dialogue: enableMentorDialogue,
            enable_rules: enableAuditRules,
          },
        },
        {
          timeout: 30000000,
          headers: {
            'Content-Type': 'application/json',
          },
        }
      );

      if (response.data && response.data.request_id) {
        const taskId = response.data.request_id;
        setAuditTaskId(taskId);
        setTaskStatus(response.data);
        updateStepStatus(0, 'finish', '任务已提交');

        message.success('评审任务已提交，正在处理中...');

        // 2. 开始轮询任务状态
        pollTaskStatus(taskId);
      } else {
        throw new Error('调度器返回格式错误');
      }

    } catch (error) {
      console.error('提交评审失败:', error);
      setAuditStatus('failed');
      updateStepStatus(0, 'error', '提交失败');

      let errorMessage = '提交评审失败';
      if (error.response) {
        console.error('错误详情:', error.response.data);
        errorMessage = error.response.data?.detail || error.response.data?.message || errorMessage;
      } else if (error.message) {
        errorMessage = error.message;
      }

      message.error(errorMessage);
      setLoading(false);
    }
  };

  // 更新审计步骤状态
  const updateStepStatus = (index, status, description) => {
    setAuditSteps(prev => {
      const newSteps = [...prev];
      newSteps[index] = { ...newSteps[index], status, description };
      return newSteps;
    });
  };

  // 轮询任务状态
  const pollTaskStatus = (taskId) => {
    if (pollIntervalRef.current) {
      clearInterval(pollIntervalRef.current);
    }

    pollIntervalRef.current = setInterval(async () => {
      try {
        const response = await axios.get(`${ORCHESTRATOR_API_URL}/api/v1/task/${taskId}`, {
          timeout: 100000000,
        });

        const status = response.data;
        setTaskStatus(status);

        // 更新整体进度
        if (status.progress) {
          const totalTasks = Object.keys(status.progress).length;
          const completedTasks = Object.values(status.progress).filter(s => s === 'SUCCESS').length;
          const progress = Math.round((completedTasks / totalTasks) * 100) || 0;
          setAuditProgress(progress);
          setReviewProgress(progress);

          // 更新各个Agent的状态
          updateAgentProgress(status.progress);
        }

        // 检查任务完成状态
        if (status.overall_status === 'SUCCESS') {
          clearInterval(pollIntervalRef.current);
          setAuditStatus('success');
          setLoading(false);

          // 处理最终结果
          if (status.aggregated_report) {
            processAuditResults(status.aggregated_report);
            updateStepStatus(5, 'finish', '结果聚合完成');
            message.success('智能评审完成！');
          } else {
            // 如果没有聚合报告，使用状态数据
            processTaskStatus(status);
          }
        } else if (status.overall_status === 'FAILED') {
          clearInterval(pollIntervalRef.current);
          setAuditStatus('failed');
          setLoading(false);
          updateStepStatus(5, 'error', '处理失败');
          message.error('评审任务失败');
        }

      } catch (error) {
        console.error('轮询任务状态失败:', error);
        // 继续轮询，不中断
      }
    }, 2000);
  };

  // 更新Agent进度状态
  const updateAgentProgress = (progressDict) => {
    const agentMapping = {
      'logic_agent': 1,
      'experiment_agent': 2,
      'format_agent': 3,
      'citation_agent': 4
    };

    Object.entries(progressDict).forEach(([key, status]) => {
      const [agentName] = key.split('_chunk_');
      if (agentMapping[agentName] !== undefined) {
        const stepIndex = agentMapping[agentName];

        if (status === 'SUCCESS') {
          updateStepStatus(stepIndex, 'finish', '处理完成');
        } else if (status === 'RUNNING') {
          updateStepStatus(stepIndex, 'process', '正在处理');
        } else if (status === 'FAILED') {
          updateStepStatus(stepIndex, 'error', '处理失败');
        }
      }
    });
  };

  /** 去掉 evidence/正文中重复的「级别: Critical」等与列表 Tag 重复的片段 */
  const stripEmbeddedIssueLevel = (text) => {
    if (!text || typeof text !== 'string') return '';
    return text
      .replace(/\s*级别[:：]\s*(Critical|Major|Minor|Warning|Pass|Info)\s*/gi, ' ')
      .replace(/\s*\(?(严重度|等级|级别)[:：]\s*(Critical|Major|Minor)\)?\s*/gi, ' ')
      .replace(/\s+/g, ' ')
      .trim();
  };

  /**
   * 与 audit_reflection severity_calibration 对齐：纯缩写/英文全称书写格式类不应展示为 Critical。
   * 用于缓存或未重跑反思时的列表展示兜底。
   */
  const isBenignCriticalIssueText = (text) => {
    const s = String(text || '');
    if (!s.trim()) return false;
    if (/(伪造|篡改|造假|学术不端|数据造假|结论不成立|逻辑谬误)/.test(s)) return false;
    if (s.includes('术语缩写定义格式不一致')) return true;
    if (s.includes('定义格式不一致') && s.includes('英文全称')) return true;
    if (
      s.includes('英文全称') &&
      (s.includes('缺少空格') || s.includes('应为小写') || s.includes('应为大写') || s.includes('后缺少'))
    ) {
      return true;
    }
    // 正文/表数值一致 + 误差棒类呈现问题，不应标 Critical（与 severity_calibration 对齐）
    if (
      s.includes('数值一致') &&
      !s.includes('数值不一致') &&
      (s.includes('表') || s.includes('图表') || s.includes('误差棒') || s.includes('不确定性'))
    ) {
      return true;
    }
    if (s.includes('不应标为Critical') || s.includes('裁决为内部意见整合')) return true;
    return false;
  };

  // 冲突裁决中有一类仅用于解释审计组关系的内部话术，例如
  // “两组意见针对不同问题，应分别处理”。它不是论文缺陷，即使旧缓存或
  // 旧版服务仍把它放进 issue 数组，右侧论文问题列表也必须将其隐藏。
  const isInternalConflictResolutionText = (text) => {
    const s = String(text || '');
    const markers = [
      '两组意见针对不同问题',
      '不存在实质冲突',
      '不构成实质性冲突',
      '不构成实质冲突',
      '意见不构成实质性冲突',
      '意见不构成实质冲突',
      '并非真正的冲突',
      '无直接冲突',
      '两者独立存在',
      '两者独立',
      '审计维度不同',
      '并非对同一事实的矛盾判断',
      '结论仅针对引用格式',
      '不涉及术语一致性',
      '与格式审计组的发现不矛盾',
      '属于格式规范问题，应予以采纳',
      '应分别处理',
      '应分别修正'
    ];
    return markers.some((marker) => s.includes(marker));
  };

  // 将反思评估 issues 转为表格/列表行
  const buildReflectionIssueRows = (reflection) => {
    if (!reflection) return [];
    const rows = [];
    const push = (arr, tag) => {
      (arr || []).forEach((issue) => {
        const o = typeof issue === 'object' && issue !== null ? issue : { description: String(issue) };
        // 右侧只展示论文自身的问题，不展示审计组之间的冲突裁决说明。
        if (
          isInternalConflictResolutionText(
            `${o.description || ''} ${o.evidence || ''} ${o.suggestion || ''}`
          )
        ) {
          return;
        }
        let cleanTitle = o.description || '';
        cleanTitle = cleanTitle.replace(/^(\[.*?\]\s*)+/, '').trim();
        cleanTitle = stripEmbeddedIssueLevel(cleanTitle);
        const rawLoc = o.evidence || (Array.isArray(o.agents) ? o.agents.join('、') : '') || '';
        const location = stripEmbeddedIssueLevel(rawLoc);
        let level = tag;
        if (tag === 'Critical' && isBenignCriticalIssueText(`${cleanTitle} ${location}`)) {
          level = 'Major';
        }
        rows.push({
          title: cleanTitle,
          location,
          description: o.description || '',
          suggestion: (o.suggestion || '').trim(),
          level
        });
      });
    };
    push(reflection.critical_issues, 'Critical');
    push(reflection.major_issues, 'Major');
    push(reflection.minor_issues, 'Minor');

    const levelRank = { Critical: 3, Major: 2, Minor: 1, Warning: 2, Info: 0, Pass: 0 };
    const byTitle = new Map();
    for (const r of rows) {
      const k = (r.title || '').replace(/\s+/g, ' ').trim().toLowerCase();
      if (!k) continue;
      const prev = byTitle.get(k);
      const rnk = levelRank[r.level] ?? 0;
      const pnk = prev ? (levelRank[prev.level] ?? 0) : -1;
      if (!prev || rnk > pnk) {
        byTitle.set(k, { ...r });
      }
    }
    const out = Array.from(byTitle.values());
    out.sort(
      (a, b) =>
        (levelRank[b.level] ?? 0) - (levelRank[a.level] ?? 0) ||
        String(a.title || '').localeCompare(String(b.title || ''), 'zh-CN')
    );
    return out;
  };

  // 处理审计结果
  const processAuditResults = (aggregatedReport) => {
    const score = aggregatedReport.overall_score ?? 0;
    const reflection = aggregatedReport.reflection || null;
    const verdictText = aggregatedReport.verdict || (reflection && reflection.verdict) || '';

    const paperId =
      aggregatedReport.paper_id ||
      (reflection && reflection.paper_id) ||
      null;

    const formattedResults = {
      overall_score: score,
      grade: getGrade(score),
      conclusion: verdictText || getConclusion(score),
      paper_id: paperId,
      review_items: buildReviewItemsFromDetails(aggregatedReport),
      logic_review_details: getReviewDetails(aggregatedReport, 'logic'),
      data_review_details: getReviewDetails(aggregatedReport, 'experiment'),
      format_review_details: getReviewDetails(aggregatedReport, 'format'),
      citation_review_details: getReviewDetails(aggregatedReport, 'citation'),
      reflection_review_details: buildReflectionIssueRows(reflection),
      reflection,
      needs_human_review: aggregatedReport.needs_human_review,
      human_review_reason: aggregatedReport.human_review_reason,
      verdict: verdictText,
      aggregated_report: aggregatedReport,
      audit_details: aggregatedReport.details_by_chunk || {},
      group_results: buildFullGroupResults(aggregatedReport)
    };

    setReviewResults(formattedResults);
  };

  /** 从反思服务下载本轮 Markdown 评估报告 */
  const downloadReflectionReport = async () => {
    const pid =
      reviewResults?.paper_id ||
      reviewResults?.aggregated_report?.paper_id ||
      reviewResults?.reflection?.paper_id;
    if (!pid) {
      message.warning('暂无论文 ID，无法下载报告');
      return;
    }
    setReportDownloadLoading(true);
    try {
      const base = String(REFLECTION_API_URL || '').replace(/\/$/, '');
      const res = await fetch(`${base}/api/report/${encodeURIComponent(pid)}`);
      if (!res.ok) {
        throw new Error(await res.text().catch(() => `HTTP ${res.status}`));
      }
      const blob = await res.blob();
      const dispo = res.headers.get('Content-Disposition') || '';
      let fname = `review_report_${pid}.md`;
      const m = /filename\*?=(?:UTF-8'')?["']?([^";\n]+)/i.exec(dispo);
      if (m && m[1]) {
        try {
          fname = decodeURIComponent(m[1].replace(/['"]/g, '').trim());
        } catch {
          fname = m[1].replace(/['"]/g, '').trim();
        }
      }
      const href = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = href;
      a.download = fname;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(href);
      message.success('报告已开始下载');
    } catch {
      message.error('下载失败：请确认反思服务已启动且本轮已生成报告');
    } finally {
      setReportDownloadLoading(false);
    }
  };

  // 处理任务状态（无聚合报告时不使用模拟数据）
  const processTaskStatus = (taskStatus) => {
    message.warning(taskStatus?.message || '未获取到聚合评审报告，请稍后重试或查看调度器日志');
    setReviewResults(null);
  };

  // 综合质量等级（与反思评估 thesis_grade_verdict 四档一致：≥90 / 80–89 / 70–79 / <70）
  const getGrade = (score) => {
    if (score >= 90) return '优秀 (A)';
    if (score >= 80) return '良好 (B)';
    if (score >= 70) return '一般 (C)';
    return '较差/不通过 (F)';
  };

  /** 与 orchestrator.audit_level_from_score 一致：按组综合分映射 Critical / Warning / Pass */
  const auditLevelFromScore = (score) => {
    const s = Number(score);
    if (!Number.isFinite(s)) return 'Pass';
    if (s < 60) return 'Critical';
    if (s < 80) return 'Warning';
    return 'Pass';
  };

  // 无 reflection.verdict 时的回退文案（与指标文档第 12 节四档描述一致）
  const getConclusion = (score) => {
    if (score >= 90) {
      return '选题属前沿；文献综述全面且具有批判性；具有明显的新方法或新见解；实验可靠且对比充分；文字表达严谨、无低级错误。';
    }
    if (score >= 80) {
      return '选题难度适中；基本了解国内外动态；有一定新意；实验方案合理；仅有极少量文字瑕疵。';
    }
    if (score >= 70) {
      return '基本达到硕士水平，但创新性不强，实验对比不够充分，文字排版存在较多不规范之处。';
    }
    return '选题难度不够；拼凑痕迹明显；关键技术无横向对比；文字错误率极高。';
  };

  /** 从调度器 details_by_agent 生成矩阵行（固定 4 组，失败时仍展示并标 Failed） */
  const buildReviewItemsFromDetails = (aggregatedReport) => {
    const byAgent = aggregatedReport?.details_by_agent || {};
    return agentOrder.map(({ category, agentName }) => {
      const cfg = agentConfigs[category];
      const d = byAgent[agentName];
      if (!d) {
        return {
          title: cfg.name,
          category,
          score: 0,
          status: 'Unknown',
          description: cfg.description
        };
      }
      const ok = d.status === 'SUCCESS';
      const status = ok ? auditLevelFromScore(d.score) : 'Failed';

      const fallbackHint = d.score_fallback
        ? '（调度器未解析到分数，已用随机分占位，请以 Agent 原始响应为准）'
        : '';
      const failText = [d.error, d.response_text].filter(Boolean).join(' — ') || '该审计组调用失败';

      return {
        title: cfg.name,
        category,
        score: ok ? Math.round(Number(d.score) || 0) : 0,
        status,
        description: ok ? `${cfg.description}${fallbackHint ? ` ${fallbackHint}` : ''}` : failText
      };
    });
  };

  /** 综合评分区「审计组评分详情」与矩阵一致：始终 4 条 */
  const buildFullGroupResults = (aggregatedReport) => {
    const byAgent = aggregatedReport?.details_by_agent || {};
    return agentOrder.map(({ category, agentName, groupId }) => {
      const cfg = agentConfigs[category];
      const d = byAgent[agentName];
      const ok = d && d.status === 'SUCCESS';
      const displayLevel = ok ? auditLevelFromScore(d.score) : 'Failed';

      return {
        group_id: groupId,
        group_name: cfg.name,
        audit_results: [
          {
            level: displayLevel,
            score: ok ? Math.round(Number(d.score) || 0) : 0
          }
        ]
      };
    });
  };

  // 获取详细评审信息（按 group_id / 中文组名匹配）
  const getReviewDetails = (aggregatedReport, agentType) => {
    const gid = (g) => {
      const v = g.group_id;
      const n = typeof v === 'string' ? parseInt(v, 10) : v;
      return Number.isFinite(n) ? n : null;
    };
    const matchers = {
      logic: (g) => gid(g) === 3 || (g.group_name && g.group_name.includes('逻辑')),
      experiment: (g) => gid(g) === 5 || (g.group_name && g.group_name.includes('实验')),
      format: (g) => gid(g) === 2 || (g.group_name && g.group_name.includes('格式')),
      citation: (g) => gid(g) === 6 || (g.group_name && g.group_name.includes('文献'))
    };
    const match = matchers[agentType];
    const group = match
      ? aggregatedReport.group_results?.find((g) => match(g))
      : null;

    if (!group || !group.audit_results) return [];

    return group.audit_results.map(item => ({
      title: item.point,
      location: `章节: ${item.location?.section || '未指定'}`,
      description: item.description,
      suggestion: item.suggestion,
      level: item.level,
      score: item.score
    }));
  };

  // 重置状态
  const resetState = () => {
    setPaperContent('');
    setReviewResults(null);
    setUploadedFile(null);
    setFileSize(0);
    setReviewProgress(0);
    setAuditProgress(0);
    setAuditTaskId(null);
    setTaskStatus(null);
    setAuditStatus('idle');
    setAuditSteps([]);
    setSelectedFile(null);

    if (pollIntervalRef.current) {
      clearInterval(pollIntervalRef.current);
    }

    message.info('已重置所有状态');
  };

  // 下载Markdown文件
  const downloadMarkdown = () => {
    if (!paperContent) {
      message.warning('没有Markdown内容可下载');
      return;
    }

    const blob = new Blob([paperContent], { type: 'text/markdown' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    const base = (uploadedFile || 'document').replace(/\.(pdf|md)$/i, '');
    a.download = `${base || 'document'}.md`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);

    message.success('Markdown文件下载成功！');
  };

  // 文件上传配置
  const uploadProps = {
    name: 'file',
    multiple: false,
    accept: '.pdf',
    showUploadList: false,
    beforeUpload: (file) => {
      if (!file.type.includes('pdf') && !file.name.toLowerCase().endsWith('.pdf')) {
        message.error('只支持PDF格式的文件');
        return false;
      }

      const isLt200M = file.size / 1024 / 1024 < 200;
      if (!isLt200M) {
        message.error('文件大小不能超过200MB');
        return false;
      }

      processPDFFile(file);
      return false;
    },
  };

  const reflectionDetailRows = reviewResults?.reflection_review_details ?? [];

  return (
    <>
    {messageContextHolder}
    <ReviewWorkspace
      apiStatus={apiStatus}
      auditStatus={auditStatus}
      auditProgress={auditProgress}
      auditSteps={auditSteps}
      paperContent={paperContent}
      uploadedFile={uploadedFile}
      selectedFile={selectedFile}
      fileSize={fileSize}
      reviewProgress={reviewProgress}
      loading={loading}
      converting={converting}
      auditTaskId={auditTaskId}
      taskStatus={taskStatus}
      reviewResults={reviewResults}
      issues={reflectionDetailRows}
      enableMentorDialogue={enableMentorDialogue}
      enableAuditRules={enableAuditRules}
      uploadProps={uploadProps}
      fileInputRef={fileInputRef}
      onFileSelect={(event) => {
        const file = event.target.files?.[0];
        if (file) uploadProps.beforeUpload(file);
        event.target.value = '';
      }}
      onStartReview={startReview}
      onReset={resetState}
      onDownloadMarkdown={downloadMarkdown}
      onDownloadReport={downloadReflectionReport}
      onCheckHealth={checkApiHealth}
      onMentorChange={setEnableMentorDialogue}
      onRulesChange={setEnableAuditRules}
      reportDownloadLoading={reportDownloadLoading}
    />
    </>
  );
};

export default App;
