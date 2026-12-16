import type { ProviderProfile } from './useProviderConfigurationState'

// Public reference only. Keep in sync with docs/provider-capacity.md.
// Runtime eligibility comes exclusively from the server.
type Reference = { id: string; use: string; window: string }
export const modelReferences: Record<ProviderProfile['integration'], readonly Reference[]> = {
  mistral: [],
  cohere: [],
  groq: [
    { id: 'openai/gpt-oss-120b', use: 'Reasoning and code review', window: '131,072 context' },
    { id: 'openai/gpt-oss-20b', use: 'Short code drafts', window: '131,072 context' },
  ],
  gemini: [{ id: 'gemini-3.5-flash-lite', use: 'Long public documents', window: '1,048,576 input' }],
  openrouter: [
    { id: 'openai/gpt-oss-120b:free', use: 'Review public text', window: 'Check route limits' },
  ],
  cloudflare: [
    {
      id: '@cf/meta/llama-3.1-8b-instruct-fp8-fast',
      use: 'Classification',
      window: 'Check current catalog',
    },
  ],
  ollama: [
    { id: 'qwen3.5:4b', use: 'Private drafts and local planning', window: 'Check installed context' },
  ],
}
