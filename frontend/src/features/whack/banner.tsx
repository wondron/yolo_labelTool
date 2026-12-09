import { useEffect, useState } from 'react'
import { MessageBanner } from '../../components/MessageBanner'
import type { Banner, ShowBanner } from './WhackPanel'

/** 只是说一声「成了」、没有按钮可点的提示，过这么久自己消失。 */
const BANNER_MS = 6000

/** 页面顶上的一条提示。它盖在滚动的页面上，所以只是报告成功的那种不会一直留着。 */
export function useBanner(): [Banner | null, ShowBanner] {
  const [banner, setBanner] = useState<Banner | null>(null)
  useEffect(() => {
    if (!banner || banner.kind !== 'success' || banner.action) return
    const timer = window.setTimeout(() => setBanner(null), BANNER_MS)
    return () => window.clearTimeout(timer)
  }, [banner])
  return [banner, setBanner]
}

export function BannerLine({ banner, onClose }: { banner: Banner; onClose: () => void }) {
  return (
    <MessageBanner kind={banner.kind} onClose={onClose}>
      {banner.text}
      {banner.action && (
        <button type="button" className="mg-text-button wk-banner-action" onClick={banner.action.run}>
          {banner.action.label}
        </button>
      )}
    </MessageBanner>
  )
}
