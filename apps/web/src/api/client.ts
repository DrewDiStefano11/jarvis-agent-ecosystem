import type { ApiEnvelope } from '../types/contracts'

import { hostedResources, getResourcesToken } from './resourcesSession'

export const API_BASE = import.meta.env.VITE_API_BASE_URL ?? 'http://127.0.0.1:8000'
export const WS_URL = import.meta.env.VITE_WS_URL ?? 'ws://127.0.0.1:8000/ws/events'

export class ApiError extends Error { constructor(public code:string, message:string, public status:number){super(message)} }

export async function request<T>(path:string, init?:RequestInit):Promise<T>{
  const isHostedProviderRequest = hostedResources && path.startsWith('/api/model-configuration/')
  if (import.meta.env?.VITE_SHOWCASE && !isHostedProviderRequest) {
    const { sampleRecord } = await import('./showcase')
    return sampleRecord(path, init?.method) as T
  }
  const response = isHostedProviderRequest
    ? await fetch(path.replace('/api/model-configuration/', '/api/resources/model-configuration/'), {
      ...init,
      credentials: 'omit',
      redirect: 'error',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + getResourcesToken() },
    })
    : await fetch(API_BASE + path, {...init,headers:{'Content-Type':'application/json',...init?.headers}})
  const body = await response.json() as ApiEnvelope<T> | {error:{code:string;message:string}}
  if(!response.ok){const error='error' in body?body.error:{code:'HTTP_ERROR',message:response.statusText};throw new ApiError(error.code,error.message,response.status)}
  return (body as ApiEnvelope<T>).data
}

export async function requestText(path:string, init?:RequestInit):Promise<string>{
  if (import.meta.env?.VITE_SHOWCASE) {
    const { sampleRecord } = await import('./showcase')
    return sampleRecord(path, init?.method) as string
  }
  const response = await fetch(`${API_BASE}${path}`, init)
  if(!response.ok) throw new ApiError('ARTIFACT_READ_FAILED', 'Result artifact could not be read with the current reviewer permission', response.status)
  return response.text()
}

export const post = <T>(path:string, body?:unknown) => request<T>(path,{method:'POST',body:body === undefined ? undefined : JSON.stringify(body)})
