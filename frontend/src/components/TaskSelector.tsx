import { Select } from './ui';
import { shortId } from '../lib/format';
import type { TaskSummary } from '../api/types';

export function TaskSelector({
  tasks,
  value,
  onChange,
  ariaLabel = '选择测试项目',
  allLabel,
}: {
  tasks: TaskSummary[];
  value: string;
  onChange: (value: string) => void;
  ariaLabel?: string;
  allLabel?: string;
}) {
  const options = [
    ...(allLabel ? [{ value: '', label: allLabel }] : []),
    ...tasks.map((task) => ({
      value: task.id,
      label: `${shortId(task.id)} · ${task.title} [${task.status}]`,
    })),
  ];
  if (!allLabel && value && !tasks.some((task) => task.id === value)) {
    options.unshift({ value, label: `${shortId(value)} · current selection` });
  }
  return <Select value={value} onChange={onChange} options={options} ariaLabel={ariaLabel} />;
}