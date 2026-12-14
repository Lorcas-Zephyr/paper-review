import React, { useState } from 'react';
import { Alert, Button, ConfigProvider, Modal, Progress, Spin, Switch, Upload } from 'antd';
import {
  ApartmentOutlined, ArrowDownOutlined, ArrowRightOutlined, BookOutlined,
  CheckOutlined, CheckCircleOutlined, CloudUploadOutlined, DownloadOutlined,
  ExperimentOutlined, FilePdfOutlined, FileTextOutlined,
  FormatPainterOutlined, LayoutOutlined,
  LoadingOutlined, PlusOutlined, QuestionCircleOutlined, ReloadOutlined,
  SettingOutlined, ThunderboltOutlined,
} from '@ant-design/icons';
import './ReviewWorkspace.css';

const dimensions = [
  { key: 'logic', name: '逻辑论证', description: '论证链条、概念一致性与结论支撑', icon: ApartmentOutlined, color: 'blue' },
  { key: 'experiment', name: '实验与数据', description: '实验设计、统计依据与可复现性', icon: ExperimentOutlined, color: 'teal' },
  { key: 'format', name: '学术规范', description: '章节结构、图表编号与写作格式', icon: FormatPainterOutlined, color: 'amber' },
  { key: 'citation', name: '文献与引用', description: '引用真实性、相关性与文献时效', icon: BookOutlined, color: 'violet' },
];
const serviceNames = { upload: '论文上传', convert: '正文解析', orchestrator: '任务调度', reflection: '综合评估', citation: '文献审计', experiment: '实验审计', format: '格式审计', logic: '逻辑审计' };
const statusNames = { healthy: '连接正常', unhealthy: '连接失败', checking: '检查中', unknown: '尚未检查' };
const severityNames = { Critical: '严重', Major: '主要', Minor: '次要' };

export default function ReviewWorkspace({
  apiStatus = {}, auditStatus = 'idle', auditProgress = 0, paperContent = '',
  uploadedFile, selectedFile, fileSize = 0, reviewProgress = 0, loading = false,
  converting = false, auditTaskId, taskStatus, reviewResults, issues = [],
  enableMentorDialogue = true, enableAuditRules = true, uploadProps = {}, fileInputRef,
  onFileSelect, onStartReview, onReset, onDownloadMarkdown, onDownloadReport,
  onCheckHealth, onMentorChange, onRulesChange, reportDownloadLoading = false,
}) {
  const [showHealth, setShowHealth] = useState(false);
  const [showHelp, setShowHelp] = useState(false);
  const [showPreview, setShowPreview] = useState(false);
  const [issueFilter, setIssueFilter] = useState('all');
  const busy = loading || converting;
  const running = auditStatus === 'running' || auditStatus === 'pending';
  const ready = Boolean(uploadedFile && paperContent);
  const healthValues = Object.values(apiStatus);
  const healthy = healthValues.filter((s) => s.status === 'healthy').length;
  const unhealthy = healthValues.some((s) => s.status === 'unhealthy');
  const checking = healthValues.some((s) => s.status === 'checking');
  const score = Number(reviewResults?.overall_score ?? 0);
  const conversation = reviewResults?.reflection?.mentor_dialogue?.conversation || [];
  const mentorParagraphs = conversation.flatMap((turn) => String(turn.content || '').split(/\r?\n\s*\r?\n/).map((paragraph) => paragraph.trim()).filter(Boolean));
  const displayedIssues = issues.filter((i) => issueFilter === 'all' || i.level === issueFilter);
  const activePhase = reviewResults ? 3 : running ? 2 : converting ? 1 : ready ? 2 : 0;
  const fileName = selectedFile?.name || uploadedFile;
  const reviewItems = reviewResults?.review_items || [];
  const scrollTo = (id) => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  const groupStatus = (key) => {
    const tasks = Object.entries(taskStatus?.progress || {}).filter(([name]) => name.startsWith(`${key}_agent`));
    if (tasks.some(([, state]) => state === 'FAILED')) return 'failed';
    if (tasks.length && tasks.every(([, state]) => state === 'SUCCESS')) return 'done';
    if (tasks.some(([, state]) => state === 'RUNNING')) return 'running';
    return 'waiting';
  };

  return (
    <ConfigProvider theme={{ token: {
      colorPrimary: '#137c70', colorInfo: '#137c70', colorSuccess: '#137c70',
      colorText: '#253648', colorTextSecondary: '#718093', borderRadius: 8,
      fontFamily: '"Segoe UI", "Microsoft YaHei", sans-serif', controlHeight: 38,
    } }}>
      <div className="review-app">
        <a className="skip-link" href="#workspace">跳转到论文工作区</a>
        <aside className="workspace-sidebar">
          <a className="brand" href="#workspace" aria-label="研衡 · 学术评阅工作台">
            <span className="brand-symbol"><BookOutlined /></span>
            <span><strong>研衡<span className="brand-dot">.</span></strong></span>
          </a>
          <div className="sidebar-label">工作空间</div>
          <nav className="workspace-navigation" aria-label="主要导航">
            <a className="nav-item active" href="#workspace" aria-current="page"><LayoutOutlined /><span>论文评阅</span><span className="nav-marker" /></a>
            <button className="nav-item" disabled={!reviewResults} onClick={() => scrollTo('review-report')}><FileTextOutlined /><span>本次评阅报告</span>{reviewResults && <span className="nav-count">1</span>}</button>
            <button className="nav-item" onClick={() => setShowHelp(true)}><QuestionCircleOutlined /><span>评阅指南</span></button>
          </nav>
        </aside>

        <div className="workspace-shell">
          <header className="workspace-topbar">
            <div className="breadcrumb"><span>工作空间</span><span className="breadcrumb-slash">/</span><strong>论文评阅</strong></div>
            <div className="topbar-actions">
              <button className={`service-indicator ${unhealthy ? 'has-error' : ''}`} onClick={() => setShowHealth(true)} aria-label="查看服务状态"><span className={`status-dot ${checking ? 'checking' : ''}`} /><span>{checking ? '正在检查服务' : unhealthy ? '部分服务未连接' : healthy === 8 ? '所有服务运行正常' : '服务状态'}</span><span className="service-fraction">{healthy}/8</span></button>
              <span className="topbar-divider" /><button className="help-button" onClick={() => setShowHelp(true)} aria-label="打开评阅指南"><QuestionCircleOutlined /></button>
            </div>
          </header>

          <main id="workspace" className="workspace-main">
            <section className="workspace-intro">
              <h1>论文评阅</h1>
              <span className="workspace-state">{reviewResults ? '评阅完成' : running ? '评阅中' : converting ? '解析中' : ready ? '待评阅' : '新建评阅'}</span>
            </section>

            <ol className="review-workflow" aria-label="评阅流程">
              {['上传论文', '解析正文', '协同评阅', '查看报告'].map((name, idx) => {
                const complete = idx < activePhase || Boolean(reviewResults);
                return <li key={name} className={`${complete ? 'complete' : ''} ${idx === activePhase ? 'current' : ''}`}><span className="phase-number">{complete ? <CheckOutlined /> : `0${idx + 1}`}</span><span>{name}</span>{idx < 3 && <span className="phase-connector" />}</li>;
              })}
            </ol>

            <div className={`workspace-grid ${reviewResults ? 'has-results' : ''}`}>
              <section className="paper-panel surface" aria-labelledby="paper-panel-title">
                <div className="panel-heading"><div className="panel-title"><span className="panel-icon"><FilePdfOutlined /></span><h2 id="paper-panel-title">论文</h2></div><span className="subtle-badge">PDF</span></div>
                {!uploadedFile ? (
                  <div className="upload-content">
                    <Upload.Dragger {...uploadProps} disabled={busy} className="paper-dropzone" aria-label="上传论文 PDF">
                      <div className="document-illustration" aria-hidden="true"><span className="paper-back" /><span className="paper-front"><FileTextOutlined /><i /><i /><i /><b>PDF</b></span><span className="document-upload"><PlusOutlined /></span></div>
                      <h3>{loading ? '上传中…' : '拖拽 PDF 至此'}</h3><span className="dropzone-cta"><CloudUploadOutlined /> 选择论文文件</span><span className="upload-limits">PDF · 最大 200 MB</span>
                    </Upload.Dragger>
                    {selectedFile && <div className="selected-file"><Spin size="small" /><span>{selectedFile.name}</span></div>}
                  </div>
                ) : (
                  <div className="prepared-paper">
                    <div className="document-file"><span className="file-pdf-icon"><FilePdfOutlined /></span><div><strong title={fileName}>{fileName}</strong><span>{(fileSize / 1024 / 1024).toFixed(2)} MB <span className="file-detail-dot">·</span> {converting ? '正在解析' : ready ? '解析完成' : '已上传'}</span></div><Button type="text" onClick={onReset} disabled={busy} aria-label="移除论文"><ReloadOutlined /></Button></div>
                    {converting || (loading && !running) ? <div className="parsing-state"><Spin indicator={<LoadingOutlined spin />} size="large" /><h3>{converting ? '解析中…' : '上传中…'}</h3><Progress percent={reviewProgress} showInfo={false} /></div> : ready ? <>
                      <div className="paper-stats"><div><strong>{paperContent.length.toLocaleString()}</strong><span>正文字数</span></div><div><strong>{paperContent.split('\n').length.toLocaleString()}</strong><span>正文行数</span></div><div><strong className="ready-label"><CheckCircleOutlined />已就绪</strong><span>解析状态</span></div></div>
                      <div className="paper-preview"><div className="preview-heading"><span><FileTextOutlined />正文摘录</span><button onClick={() => setShowPreview(true)}>查看全文 <ArrowRightOutlined /></button></div><p>{paperContent.replace(/<[^>]*>/g, ' ').replace(/[#*|]/g, '').replace(/\s+/g, ' ').slice(0, 350)}</p></div>
                      <Button className="markdown-download" icon={<DownloadOutlined />} onClick={onDownloadMarkdown}>下载解析正文</Button>
                    </> : <Alert type="info" showIcon message="等待正文解析完成"  />}
                  </div>
                )}
                <input ref={fileInputRef} aria-label="选择论文 PDF" type="file" accept=".pdf" hidden onChange={onFileSelect} />
                <div className="review-config"><div className="review-config-heading"><SettingOutlined />评阅设置</div><div className="setting-controls"><label><span>导师评语</span><Switch aria-label="生成导师评语" size="small" checked={enableMentorDialogue} onChange={onMentorChange} disabled={busy} /></label><label><span>审计细则</span><Switch aria-label="启用审计细则" size="small" checked={enableAuditRules} onChange={onRulesChange} disabled={busy} /></label></div></div>
                <div className="paper-panel-footer"><Button aria-label={running ? `正在评阅 ${auditProgress}%` : '开始论文评阅'} type="primary" disabled={!ready || busy} loading={running} onClick={onStartReview} icon={running ? undefined : <ThunderboltOutlined aria-hidden="true" />} size="large">{running ? `正在评阅 ${auditProgress}%` : '开始论文评阅'}</Button></div>
              </section>

              <aside className="assessment-column">
                {reviewResults ? <section className="score-panel surface" aria-labelledby="score-panel-title"><div className="panel-heading"><h2 id="score-panel-title">综合评阅结果</h2><span className="completion-label"><CheckCircleOutlined />已完成</span></div><div className="score-ring" style={{ '--score-angle': `${Math.max(0, Math.min(100, score)) * 3.6}deg` }}><div><span>综合质量评分</span><strong>{score.toFixed(1)}</strong><small>/ 100</small></div></div><div className={`grade-label ${score < 70 ? 'grade-low' : ''}`}>{reviewResults.grade}</div><p className="score-conclusion">{reviewResults.conclusion || reviewResults.verdict}</p><div className="score-summary"><span><b>{reviewItems.filter((i) => !['Failed', 'Unknown'].includes(i.status)).length}</b>个维度完成</span><span><b>{issues.length}</b>项论文发现</span></div><Button block icon={<ArrowDownOutlined />} onClick={() => scrollTo('review-report')}>查看完整反馈</Button></section> : <section className="dimensions-panel surface"><div className="panel-heading"><h2>{running ? '评阅进度' : '审阅维度'}</h2></div><div className="dimension-list">{dimensions.map(({ key, name, description, icon: Icon, color }) => { const state = groupStatus(key); return <div className="dimension-row" key={key}><span className={`dimension-icon ${color}`}><Icon /></span><h3>{name}</h3>{running ? <span className={`group-state ${state}`} aria-label={`${name}${state === 'done' ? '已完成' : state === 'failed' ? '失败' : '等待中'}`}>{state === 'done' ? <CheckOutlined /> : state === 'running' ? <LoadingOutlined spin /> : state === 'failed' ? '!' : '·'}</span> : <span className="dimension-tick" aria-hidden="true">—</span>}</div>; })}</div></section>}

                {auditStatus === 'failed' && <Alert type="error" showIcon message="本次评阅未完成" description="请检查服务连接后重新提交。已解析的论文正文仍然保留。" />}
              </aside>
            </div>

            {(running || reviewResults) && <section className="audit-overview surface"><div className="section-heading"><div><h2>四维审阅概览</h2></div><span className="subtle-badge">{reviewResults ? '审阅已结束' : '实时任务状态'}</span></div><div className="audit-dimension-grid">{dimensions.map(({ key, name, icon: Icon, color, description }) => { const item = reviewItems.find((i) => i.category === key); const state = groupStatus(key); const successful = item && !['Failed', 'Unknown'].includes(item.status); return <div key={key} className="audit-dimension"><div className="audit-dimension-title"><span className={`dimension-icon ${color}`}><Icon /></span><strong>{name}</strong></div><div className="dimension-score">{item ? successful ? <><b>{item.score}</b><span>/ 100</span></> : <span className="failed-dimension">{item.status === 'Failed' ? '审阅失败' : '暂无结果'}</span> : <span className="running-dimension">{state === 'done' ? '分析完成' : state === 'running' ? '正在分析' : state === 'failed' ? '处理失败' : '等待分析'}</span>}<span className={`audit-level ${successful ? item.status.toLowerCase() : state}`}>{item ? successful ? ({ Pass: '通过', Warning: '需关注', Critical: '高风险' }[item.status] || item.status) : '未完成' : state === 'done' ? <CheckOutlined /> : running ? <LoadingOutlined spin /> : '—'}</span></div>{item?.status === 'Failed' && <p>{item.description}</p>}<div className="dimension-track"><span style={{ width: `${item && successful ? item.score : state === 'done' ? 100 : 0}%` }} /></div></div>; })}</div></section>}

            {reviewResults && <section id="review-report" className="reflection-report-section"><div className="section-heading report-section-heading"><div><h2>评阅反馈</h2></div><Button type="primary" icon={<DownloadOutlined />} disabled={!reviewResults.paper_id} loading={reportDownloadLoading} onClick={onDownloadReport}>下载评估报告</Button></div>
              <div className="feedback-grid"><article className="mentor-panel surface"><div className="panel-heading"><div className="panel-title"><span className="mentor-avatar"><BookOutlined /></span><div><h2>导师对论文的评语</h2></div></div></div><div className="mentor-prose">{mentorParagraphs.length ? mentorParagraphs.map((paragraph, idx) => <p key={idx}>{paragraph}</p>) : <div className="report-empty"><FileTextOutlined /><h3>本次未生成导师评语</h3></div>}</div></article>
                <section className="issues-panel surface"><div className="panel-heading"><div><h2>论文问题清单 <span className="issue-total">{issues.length}</span></h2></div></div><div className="issue-filters" aria-label="问题严重程度">{[['all', '全部问题'], ['Critical', '严重问题'], ['Major', '主要问题'], ['Minor', '次要问题']].map(([value, label]) => <button key={value} className={issueFilter === value ? 'selected' : ''} aria-pressed={issueFilter === value} onClick={() => setIssueFilter(value)}>{label}<span>{value === 'all' ? issues.length : issues.filter((i) => i.level === value).length}</span></button>)}</div><ul className="paper-issues" aria-label="论文问题列表">{displayedIssues.map((item, idx) => <li key={`${item.title}-${idx}`}><div className="issue-heading"><span className={`severity-dot ${item.level.toLowerCase()}`} /><span className={`severity-label ${item.level.toLowerCase()}`}>{severityNames[item.level] || item.level}</span><span className="issue-number">{String(idx + 1).padStart(2, '0')}</span></div><h3>{item.title}</h3>{item.location && <p className="issue-evidence"><span>依据</span>{item.location}</p>}{item.suggestion && <p className="issue-suggestion"><span>修改建议</span>{item.suggestion}</p>}</li>)}</ul>{!displayedIssues.length && <div className="report-empty"><CheckCircleOutlined /><h3>{issues.length ? '该级别暂无问题' : '本次未发现分级问题'}</h3></div>}</section></div>
            </section>}

          </main>
        </div>
        <Modal title="服务连接状态" open={showHealth} onCancel={() => setShowHealth(false)} footer={<Button icon={<ReloadOutlined />} onClick={onCheckHealth} loading={checking}>重新检查</Button>}><div className="service-list">{Object.entries(serviceNames).map(([key, name]) => { const state = apiStatus[key] || { status: 'unknown' }; return <div key={key}><strong>{name}</strong><span className={`service-state ${state.status}`}><i />{state.error || statusNames[state.status] || '尚未检查'}</span></div>; })}</div></Modal>
        <Modal title="评阅指南" open={showHelp} onCancel={() => setShowHelp(false)} footer={<Button onClick={() => setShowHelp(false)}>关闭</Button>}><ol className="help-content"><li>上传 PDF，等待解析完成。</li><li>选择评阅设置，开始评阅。</li><li>查看结果或下载报告。</li></ol></Modal>
        <Modal title="解析正文" open={showPreview} onCancel={() => setShowPreview(false)} footer={<Button icon={<DownloadOutlined />} onClick={onDownloadMarkdown}>下载 Markdown</Button>} width={860}><pre className="full-paper-preview">{paperContent}</pre></Modal>
      </div>
    </ConfigProvider>
  );
}
