import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import axios from 'axios';
import App from './App';

jest.mock('axios', () => ({ __esModule: true, default: { get: jest.fn(), post: jest.fn() } }));

const markdown = '# 测试论文\n## 实验设计\n本研究采用三组对照实验。';
const report = {
  overall_score: 86.4,
  paper_id: 'ui-test-paper',
  verdict: '论文论证完整，实验对照仍需补充。',
  details_by_agent: {
    logic_agent: { status: 'SUCCESS', score: 92 },
    experiment_agent: { status: 'SUCCESS', score: 78 },
    format_agent: { status: 'SUCCESS', score: 95 },
    citation_agent: { status: 'SUCCESS', score: 84 },
  },
  group_results: [],
  reflection: {
    paper_id: 'ui-test-paper',
    critical_issues: [],
    major_issues: [
      { description: '缺少对照实验', evidence: '实验章节仅报告单一方案。', suggestion: '增加基线对照。' },
      { description: '两组意见针对不同问题，应分别处理。', evidence: '审计维度不同' },
      { description: '文献审计组的结论仅针对引用格式，不涉及术语一致性，因此与格式审计组的发现不矛盾。格式审计组指出的术语不一致问题属于格式规范问题，应予以采纳。', evidence: '两组的评阅范围不同。' },
    ],
    minor_issues: [],
    mentor_dialogue: { conversation: [{ role: 'mentor', content: '论文研究目标清晰，建议补充基线对照。' }] },
  },
};

beforeEach(() => {
  axios.get.mockReset();
  axios.post.mockReset();
  axios.get.mockImplementation(async (url) => ({ status: 200, data: url.includes('/api/v1/task/') ? {
    overall_status: 'SUCCESS',
    progress: { logic_agent: 'SUCCESS', experiment_agent: 'SUCCESS', format_agent: 'SUCCESS', citation_agent: 'SUCCESS' },
    aggregated_report: report,
  } : { status: 'healthy' } }));
  axios.post.mockImplementation(async (url) => {
    if (url.endsWith('/upload')) return { data: { success: true, file_name: 'stored-paper.pdf', file_size: 1000, file_path: '/uploads/stored-paper.pdf' } };
    if (url.endsWith('/convert/from-path')) return { data: { success: true, markdown } };
    if (url.endsWith('/api/v1/audit')) return { data: { request_id: 'ui-request-1' } };
    throw new Error(`Unexpected endpoint: ${url}`);
  });
});

test('renders the workbench with the review action disabled before PDF upload', async () => {
  render(<App />);
  expect(screen.getByRole('heading', { name: '论文评阅', level: 1 })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '开始论文评阅' })).toBeDisabled();
  await screen.findByText('所有服务运行正常');
});

test('shows validation feedback and does not upload a non-PDF file', async () => {
  render(<App />);
  fireEvent.change(screen.getByLabelText('选择论文 PDF'), { target: { files: [new File(['text'], 'notes.txt', { type: 'text/plain' })] } });
  expect(await screen.findByText('只支持PDF格式的文件')).toBeVisible();
  expect(axios.post).not.toHaveBeenCalled();
});

test('does not label an HTTP 200 unhealthy service as healthy', async () => {
  axios.get.mockImplementation(async (url) => ({ status: 200, data: url.includes('agent-experiment') ? {
    status: 'unhealthy', components: { ai_client: { status: 'unhealthy', error: '模型服务认证失败' } },
  } : { status: 'healthy' } }));
  render(<App />);
  await screen.findByText('7/8');
  expect(screen.queryByText('所有服务运行正常')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '查看服务状态' }));
  expect(within(screen.getByRole('dialog')).getByText('模型服务认证失败')).toBeInTheDocument();
});

test('preserves PDF upload, conversion, audit submission and paper-only findings', async () => {
  render(<App />);
  const file = new File(['%PDF-1.4 test fixture'], '论文.pdf', { type: 'application/pdf' });
  fireEvent.change(screen.getByLabelText('选择论文 PDF'), { target: { files: [file] } });
  await waitFor(() => expect(screen.getByRole('button', { name: '开始论文评阅' })).toBeEnabled());
  expect(axios.post.mock.calls[0][1].get('file')).toBe(file);
  expect(axios.post).toHaveBeenCalledWith(expect.stringContaining('/convert/from-path'), expect.objectContaining({ file_path: '/uploads/stored-paper.pdf' }), expect.any(Object));
  fireEvent.click(screen.getByRole('button', { name: '开始论文评阅' }));
  await waitFor(() => expect(screen.getByText('86.4')).toBeInTheDocument(), { timeout: 5000 });
  const submission = axios.post.mock.calls.find(([url]) => url.endsWith('/api/v1/audit'));
  expect(submission[1]).toEqual({ title: 'stored-paper', content: markdown, config: { enable_mentor_dialogue: true, enable_rules: true } });
  const list = screen.getByRole('list', { name: '论文问题列表' });
  expect(within(list).getByText('缺少对照实验')).toBeInTheDocument();
  expect(within(list).queryByText(/两组意见/)).not.toBeInTheDocument();
  expect(within(list).queryByText(/文献审计组的结论仅针对引用格式/)).not.toBeInTheDocument();
  expect(screen.getByText('论文研究目标清晰，建议补充基线对照。')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '移除论文' }));
  expect(screen.getByRole('button', { name: '开始论文评阅' })).toBeDisabled();
  expect(screen.queryByText('86.4')).not.toBeInTheDocument();
});
