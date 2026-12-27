/** 做题页编辑器支持的语言 */
export const EDITOR_LANGUAGES = [
  { value: 'c', label: 'C', filename: 'main.c' },
  { value: 'cpp', label: 'C++', filename: 'main.cpp' },
  { value: 'python', label: 'Python 3', filename: 'main.py' },
  { value: 'java', label: 'Java 17', filename: 'Main.java' },
] as const;

export const isEditorLanguage = (language: string) =>
  EDITOR_LANGUAGES.some((item) => item.value === language);

const EXTRA_LABELS: Record<string, string> = { go: 'Go', javascript: 'JavaScript' };

/** 判题支持的全部语言，用于筛选和展示 */
export const JUDGE_LANGUAGES = [
  ...EDITOR_LANGUAGES.map(({ value, label }) => ({ value: value as string, label: label as string })),
  ...Object.entries(EXTRA_LABELS).map(([value, label]) => ({ value, label })),
];

export const getLanguageLabel = (language: string) =>
  JUDGE_LANGUAGES.find((item) => item.value === language)?.label ?? language;
