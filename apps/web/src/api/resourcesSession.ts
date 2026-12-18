export const hostedResources = import.meta.env.VITE_RESOURCES_HOSTED === '1'

let operatorToken = ''

export function setResourcesToken(token: string) {
  operatorToken = token
}

export function getResourcesToken(): string {
  return operatorToken
}
