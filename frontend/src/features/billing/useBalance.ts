/** 积分余额：顶栏展示 + 任何扣分动作后主动刷新。 */

import { useCallback, useEffect, useState } from 'react'

import { api } from '@/api/client'
import type { PointBalance } from '@/api/types'

const EVENT = 'aidrama:balance'

export function notifyBalanceChanged() {
  window.dispatchEvent(new Event(EVENT))
}

export function useBalance() {
  const [balance, setBalance] = useState<PointBalance | null>(null)

  const refresh = useCallback(() => {
    void api
      .get<PointBalance>('/billing/balance')
      .then(setBalance)
      .catch(() => undefined)
  }, [])

  useEffect(() => {
    refresh()
    const timer = window.setInterval(refresh, 30000)
    window.addEventListener(EVENT, refresh)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener(EVENT, refresh)
    }
  }, [refresh])

  return { balance, refresh }
}
