import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import ReviewWorkspace from './ReviewWorkspace';

const defaults = {
  apiStatus: {}, agentConfigs: {}, auditStatus: 'idle', auditProgress: 0,
  paperContent: '', uploadedFile: null, fileSize: 0, reviewProgress: 0,
  loading: false, converting: false, selectedFile: null, auditSteps: [],
  enableMentorDialogue: true, enableAuditRules: true, uploadProps: {},
  fileInputRef: { current: null }, issues: [],
};

test('keeps review unavailable until a paper has been parsed', () => {
  const { rerender } = render(<ReviewWorkspace {...defaults} />);
  expect(screen.getByRole('button', { name: '开始论文评阅' })).toBeDisabled();
  rerender(<ReviewWorkspace {...defaults} uploadedFile="paper.pdf" paperContent="# 论文正文" />);
  expect(screen.getByRole('button', { name: '开始论文评阅' })).toBeEnabled();
});

test('filters paper issues without changing the mentor review', () => {
  render(<ReviewWorkspace {...defaults}
    reviewResults={{ overall_score: 82, grade: '良好', paper_id: 'paper-1', review_items: [], reflection: {
      mentor_dialogue: { conversation: [{ role: 'mentor', content: '论文研究问题清晰，建议补充实验对照。' }] },
    } }}
    issues={[
      { title: '实验缺少对照', level: 'Major', suggestion: '增加基线实验。' },
      { title: '图表标题需要统一', level: 'Minor' },
    ]}
  />);
  fireEvent.click(screen.getByRole('button', { name: /主要问题/ }));
  const list = screen.getByRole('list', { name: '论文问题列表' });
  expect(within(list).getByText('实验缺少对照')).toBeInTheDocument();
  expect(within(list).queryByText('图表标题需要统一')).not.toBeInTheDocument();
  expect(screen.getByText('论文研究问题清晰，建议补充实验对照。')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /全部问题/ }));
  expect(within(list).getByText('图表标题需要统一')).toBeInTheDocument();
});

test('discloses actual service states through the status control', () => {
  render(<ReviewWorkspace {...defaults} apiStatus={{
    upload: { status: 'healthy' }, logic: { status: 'unhealthy', error: '连接失败' },
  }} />);
  fireEvent.click(screen.getByRole('button', { name: /服务状态/ }));
  const dialog = screen.getByRole('dialog');
  expect(within(dialog).getByText('论文上传')).toBeInTheDocument();
  expect(within(dialog).getByText('连接失败')).toBeInTheDocument();
});

test('does not display internal confidence review reasons above paper feedback', () => {
  render(<ReviewWorkspace {...defaults} reviewResults={{
    overall_score: 82, grade: '良好', review_items: [], needs_human_review: true,
    human_review_reason: '置信度0.03低于阈值0.7; 置信度0.03低于阈值0.7',
    reflection: { mentor_dialogue: { conversation: [{ role: 'mentor', content: '论文仍需补充实验对照。' }] } },
  }} />);
  expect(screen.queryByText('建议进一步核对原文')).not.toBeInTheDocument();
  expect(screen.queryByText(/置信度0.03/)).not.toBeInTheDocument();
  expect(screen.getByText('论文仍需补充实验对照。')).toBeInTheDocument();
});


test('renders each mentor paragraph separately while preserving technical values', () => {
  const paragraphs = [
    '论文围绕预训练语言模型展开，pass@1为65.8%。',
    '实验部分需核对CODET与AlphaCode-C的对比条件。',
    '术语与缩写应在修改后统一检查。',
  ];
  const { container } = render(<ReviewWorkspace {...defaults} reviewResults={{
    overall_score: 86.3, grade: '良好', review_items: [],
    reflection: { mentor_dialogue: { conversation: [
      { role: 'mentor', content: paragraphs.join('\r\n\r\n') },
    ] } },
  }} />);
  const nodes = container.querySelectorAll('.mentor-prose p');
  expect(nodes).toHaveLength(3);
  expect(Array.from(nodes).map((node) => node.textContent)).toEqual(paragraphs);
});
