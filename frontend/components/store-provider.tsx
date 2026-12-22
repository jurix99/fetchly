"use client"

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react"
import { toast } from "sonner"

import { startDownload as apiStartDownload, detectSource, type StartDownloadOptions } from "@/lib/api"
import {
  backend,
  filtersToBackend,
  filtersToFrontend,
  qualityToBackend,
  qualityToFrontend,
  type BackendJob,
  type BackendSettings,
  type BackendWatch,
  type GenerationJob,
  type TranscriptJob,
} from "@/lib/backend"
import type { DownloadItem, DownloadStatus, Settings, Subscription } from "@/lib/types"

/** Live progress of a subscription's background sync/backfill job. */
export interface WatchProgress {
  active: boolean // job running/queued (may just be listing/checking)
  downloading: boolean // actually downloading a video right now
  percent: number
  currentTitle: string
  completed: number
  total: number
}

interface StoreValue {
  downloads: DownloadItem[]
  subscriptions: Subscription[]
  watchProgress: Record<string, WatchProgress>
  settings: Settings
  maxConcurrent: number
  bandwidthLimit: number
  globalPaused: boolean
  pausedCount: number
  restoredCount: number
  dismissRestored: () => void
  digestNewCount: number
  refreshDigestCount: () => void
  activeCount: number
  transcriptJobs: TranscriptJob[]
  transcriptActiveCount: number
  cancelTranscript: (id: string) => void
  generationJobs: GenerationJob[]
  generationActiveCount: number
  cancelGeneration: (id: string) => void
  // Sum of running/queued work across every queue (drives the activity tray badge).
  activeTotal: number
  // Failed items across every queue (drives the tray's red dot / auto-open).
  errorCount: number
  totalSpeed: string
  addDownload: (options: StartDownloadOptions) => Promise<void>
  /** One-gesture capture of a single URL (palette / paste / "+"): starts the
   *  download with preview metadata so a card shows in Mémoire at once. */
  capture: (url: string) => void
  pauseDownload: (id: string) => void
  resumeDownload: (id: string) => void
  cancelDownload: (id: string) => void
  retryDownload: (id: string) => void
  removeDownload: (id: string) => void
  reorderDownloads: (from: number, to: number) => void
  clearCompleted: () => void
  pauseAll: () => void
  resumeAll: () => void
  setMaxConcurrent: (n: number) => void
  setBandwidthLimit: (n: number) => void
  updateSettings: (patch: Partial<Settings>) => void
  toggleSubscription: (id: string) => void
  checkSubscriptionNow: (id: string) => Promise<void>
  updateSubscription: (id: string, patch: Partial<Subscription>) => void
  removeSubscription: (id: string) => void
  addSubscription: (sub: Subscription, opts?: BackfillOptions) => void
}

/** How much of a channel's back-catalogue to grab when first following it. */
export interface BackfillOptions {
  // true  -> download existing videos (optionally only those after `dateAfter`)
  // false -> seed only: ignore the back-catalogue, grab future uploads only
  backfill?: boolean
  dateAfter?: string // ISO "YYYY-MM-DD"; only with backfill
}

const StoreContext = createContext<StoreValue | null>(null)

const STATUS_MAP: Record<BackendJob["status"], DownloadStatus> = {
  queued: "queued",
  running: "downloading",
  paused: "paused",
  done: "completed",
  error: "failed",
  canceled: "canceled",
}

/** Extract a YouTube video id from a watch/share URL, if present. */
function youtubeId(url: string): string | null {
  const m =
    url.match(/[?&]v=([\w-]{11})/) ||
    url.match(/youtu\.be\/([\w-]{11})/) ||
    url.match(/\/(?:shorts|embed)\/([\w-]{11})/)
  return m ? m[1] : null
}

/** A thumbnail URL for a single YouTube video job (empty for channels/playlists). */
function youtubeThumb(url: string): string {
  const id = youtubeId(url)
  return id ? `https://i.ytimg.com/vi/${id}/hqdefault.jpg` : ""
}

/** Readable fallback name for a subscription before its title is synced:
 *  "@handle" / channel slug rather than the full URL. */
function channelHandle(url: string): string {
  try {
    const path = new URL(url).pathname.replace(/\/+$/, "")
    const seg = path.split("/").filter(Boolean)
    const at = seg.find((s) => s.startsWith("@"))
    if (at) return at
    return seg[seg.length - 1] || url
  } catch {
    return url
  }
}

function jobToDownload(j: BackendJob): DownloadItem {
  // While ffmpeg merges/converts after the streams are downloaded, show
  // "converting" rather than a stuck-looking 100% download. The post-processor
  // signal (phase) can be missed between polls, so also treat a running job
  // whose download already hit 100% as converting.
  const downloadComplete = (j.current_percent || 0) >= 99.5
  const status: DownloadStatus =
    j.status === "running" && (j.phase === "processing" || downloadComplete)
      ? "converting"
      : STATUS_MAP[j.status] ?? "queued"
  const isWatch = j.kind === "watch"
  return {
    id: j.id,
    // A watch job downloads a whole channel/playlist: show its name (or the
    // current video), never the raw channel URL.
    title: j.current_title || (isWatch ? j.playlist_title || "Synchronisation de l'abonnement" : j.url),
    // Thumbnail of the video currently downloading (set by the backend), with a
    // fallback to deriving it from a single-video job's own URL.
    thumbnail: j.current_thumbnail || (isWatch ? "" : youtubeThumb(j.url)),
    sourceUrl: j.url,
    source: detectSource(j.url),
    channel: isWatch ? "Abonnement" : undefined,
    quality: qualityToFrontend(j.quality),
    format: "MP4",
    status,
    progress: j.status === "done" ? 100 : Math.round(j.current_percent || 0),
    speed: j.current_speed || undefined,
    sizeTotal: j.total > 1 ? `${j.completed}/${j.total} vidéos` : undefined,
    error: j.error || (j.status === "error" ? "Échec du téléchargement" : undefined),
    createdAt: new Date((j.created_at || 0) * 1000).toISOString(),
    filePath: j.files?.[0],
    reports: j.reports || [],
  }
}

/** `defaults` fills what the subscription doesn't override, so the card shows what
 *  will really be downloaded. */
function watchToSub(w: BackendWatch, defaults: BackendSettings | null): Subscription {
  return {
    id: w.id,
    type: /list=|playlist/i.test(w.url) ? "playlist" : "channel",
    name: w.title || channelHandle(w.url),
    avatar: w.thumbnail || "",
    url: w.url,
    checkIntervalMinutes: w.check_interval_minutes ?? null,
    active: w.enabled,
    lastChecked: w.last_checked || new Date().toISOString(),
    dateAfter: w.date_after || "",
    // Prefer the canonical filters object; fall back to the legacy toggles so a
    // watch created before filters existed still renders correctly.
    filters: w.filters
      ? filtersToFrontend(w.filters)
      : {
          excludeShorts: w.exclude_shorts ?? false,
          excludeLives: w.exclude_lives ?? false,
          includeKeywords: [],
          excludeKeywords: [],
        },
    lastCheck: w.last_check
      ? {
          listed: w.last_check.listed,
          matched: w.last_check.matched,
          rejectedByFilters: w.last_check.rejected_by_filters,
          downloaded: w.last_check.downloaded,
        }
      : null,
    defaultQuality: qualityToFrontend(w.quality || defaults?.default_quality),
    defaultFormat: w.format || defaults?.default_format || "MP4",
    podcastFeed: w.podcast_feed ?? false,
  }
}

export function StoreProvider({ children }: { children: React.ReactNode }) {
  const [jobs, setJobs] = useState<BackendJob[]>([])
  const [transcriptJobs, setTranscriptJobs] = useState<TranscriptJob[]>([])
  const [generationJobs, setGenerationJobs] = useState<GenerationJob[]>([])
  const [watches, setWatches] = useState<BackendWatch[]>([])
  const [bset, setBset] = useState<BackendSettings | null>(null)
  const [hidden, setHidden] = useState<Set<string>>(new Set())
  // Optimistic status overrides: a control click reflects instantly, then clears
  // once the server confirms the new status (or the job reaches a terminal one).
  const [overrides, setOverrides] = useState<Record<string, DownloadStatus>>({})
  // How many jobs the server resumed after a restart (restoration banner).
  const [restoredCount, setRestoredCount] = useState(0)
  const [digestNewCount, setDigestNewCount] = useState(0)
  // Local-only settings the backend doesn't persist.
  const [local, setLocal] = useState<Partial<Settings>>({
    // maxConcurrent and bandwidthLimit are backend-persisted; leave them unset so
    // the saved values win.
    subtitles: { enabled: false, languages: [], embed: false },
    embedMetadata: false,
    embedThumbnail: true,
    embedChapters: false,
    sponsorBlock: false,
    sponsorBlockMode: "skip",
    cookiesImport: false,
    downloadArchive: true,
    theme: "dark",
    filenameTemplate: "",
  })
  const checking = useRef<Set<string>>(new Set())

  const refreshJobs = useCallback(() => backend.jobs().then(setJobs).catch(() => {}), [])
  const refreshTranscripts = useCallback(
    () => backend.transcriptJobs().then(setTranscriptJobs).catch(() => {}),
    [],
  )
  const refreshGenerations = useCallback(
    () => backend.generationJobs().then(setGenerationJobs).catch(() => {}),
    [],
  )
  const refreshWatches = useCallback(() => backend.watches().then(setWatches).catch(() => {}), [])
  const refreshDigestCount = useCallback(
    () => backend.digestNewCount().then((r) => setDigestNewCount(r.count || 0)).catch(() => {}),
    [],
  )

  useEffect(() => {
    backend.settings().then(setBset).catch(() => {})
    // How many jobs were resumed by the last server restart — fetched once so
    // the banner shows on load and doesn't reappear after the user dismisses it.
    backend.jobsRestored().then((r) => setRestoredCount(r.count || 0)).catch(() => {})
    refreshJobs()
    refreshTranscripts()
    refreshGenerations()
    refreshWatches()
    refreshDigestCount()
    const t1 = setInterval(refreshJobs, 1500)
    const t2 = setInterval(refreshWatches, 8000)
    const t3 = setInterval(refreshTranscripts, 2000)
    const t4 = setInterval(refreshDigestCount, 60000)
    const t5 = setInterval(refreshGenerations, 3000)
    return () => {
      clearInterval(t1)
      clearInterval(t2)
      clearInterval(t3)
      clearInterval(t4)
      clearInterval(t5)
    }
  }, [refreshJobs, refreshWatches, refreshTranscripts, refreshGenerations, refreshDigestCount])

  // Drop an optimistic override once the server's real status matches it (or the
  // job settled into a terminal state), so stale overrides never stick.
  useEffect(() => {
    setOverrides((prev) => {
      if (Object.keys(prev).length === 0) return prev
      const byId = new Map(jobs.map((j) => [j.id, j]))
      let changed = false
      const next: Record<string, DownloadStatus> = {}
      for (const [id, want] of Object.entries(prev)) {
        const j = byId.get(id)
        const real = j ? STATUS_MAP[j.status] : undefined
        const settled = real && ["completed", "failed", "canceled"].includes(real)
        if (!j || real === want || settled) {
          changed = true // resolved — drop the override
        } else {
          next[id] = want
        }
      }
      return changed ? next : prev
    })
  }, [jobs])

  const dismissRestored = useCallback(() => setRestoredCount(0), [])

  const settings: Settings = useMemo(
    () => ({
      downloadDir: bset?.download_dir || "/downloads",
      checkIntervalMinutes: bset?.watch_interval_minutes ?? 30,
      defaultQuality: qualityToFrontend(bset?.default_quality),
      defaultFormat: bset?.default_format || "MP4",
      filenameTemplate: local.filenameTemplate || "",
      organizeBySubfolder: bset ? bset.organize !== "flat" : true,
      // Media options are now backend-persisted; prefer the saved value (bset),
      // falling back to any optimistic local edit, then the default.
      subtitles: {
        enabled: bset?.subtitles ?? !!local.subtitles?.enabled,
        languages: (bset?.subtitle_langs ?? local.subtitles?.languages?.join(",") ?? "fr,en")
          .split(",")
          .map((x) => x.trim())
          .filter(Boolean),
        embed: bset?.embed_subtitles ?? !!local.subtitles?.embed,
      },
      embedMetadata: bset?.embed_metadata ?? !!local.embedMetadata,
      embedThumbnail: bset?.embed_thumbnail ?? local.embedThumbnail ?? true,
      embedChapters: bset?.embed_chapters ?? !!local.embedChapters,
      maxConcurrent: local.maxConcurrent ?? bset?.max_concurrent ?? 3,
      bandwidthLimit:
        local.bandwidthLimit ?? (bset?.bandwidth_limit ? String(bset.bandwidth_limit) : ""),
      sponsorBlock: bset?.sponsorblock ?? !!local.sponsorBlock,
      sponsorBlockMode: bset?.sponsorblock_mode || local.sponsorBlockMode || "skip",
      cookiesImport: !!local.cookiesImport,
      downloadArchive: bset?.download_archive ?? local.downloadArchive ?? true,
      nfoExport: bset?.nfo_export ?? !!local.nfoExport,
      theme: local.theme || "dark",
    }),
    [bset, local],
  )

  const downloads = useMemo(
    // Manual downloads always show. Subscription syncs show only while they're
    // actually downloading a video (current_title set) — so the live download
    // is visible, but a bare "checking" job doesn't clutter the list with the
    // channel itself. An optimistic override wins over the server status until
    // the next poll confirms it.
    () =>
      jobs
        .filter((j) => !hidden.has(j.id) && (j.kind !== "watch" || !!j.current_title))
        .map((j) => {
          const item = jobToDownload(j)
          return overrides[j.id] ? { ...item, status: overrides[j.id] } : item
        }),
    [jobs, hidden, overrides],
  )

  // Live count of paused downloads (drives the "N suspendus" global control).
  const pausedCount = useMemo(
    () => downloads.filter((d) => d.status === "paused").length,
    [downloads],
  )
  const subscriptions = useMemo(
    () => watches.map((w) => watchToSub(w, bset)),
    [watches, bset],
  )

  // Per-watch sync progress for the Abonnements card. Each subscription now
  // backfills as MANY single-video jobs, so we aggregate them per watch_id:
  // how many are done out of the batch, and whether any is downloading now.
  const watchProgress = useMemo(() => {
    type Acc = {
      total: number
      done: number
      active: boolean
      downloading: boolean
      currentTitle: string
    }
    const acc: Record<string, Acc> = {}
    for (const j of jobs) {
      if (j.kind !== "watch" || !j.watch_id) continue
      const a = (acc[j.watch_id] ??= {
        total: 0,
        done: 0,
        active: false,
        downloading: false,
        currentTitle: "",
      })
      a.total += 1
      if (j.status === "done") a.done += 1
      const running = j.status === "running" || j.status === "queued"
      if (running) a.active = true
      const dl = running && j.current_percent > 0 && (!!j.current_speed || j.current_percent < 100)
      if (dl) {
        a.downloading = true
        a.currentTitle = j.current_title || a.currentTitle
      }
    }
    const map: Record<string, WatchProgress> = {}
    for (const [id, a] of Object.entries(acc)) {
      map[id] = {
        active: a.active,
        downloading: a.downloading,
        percent: a.total ? Math.round((a.done / a.total) * 100) : 0,
        currentTitle: a.currentTitle,
        completed: a.done,
        total: a.total,
      }
    }
    return map
  }, [jobs])

  const activeCount = useMemo(
    () =>
      jobs.filter(
        (j: BackendJob) =>
          (j.kind !== "watch" || !!j.current_title) &&
          (j.status === "running" || j.status === "queued"),
      ).length,
    [jobs],
  )
  const totalSpeed = useMemo(() => {
    const total = jobs
      .filter((j) => j.status === "running" && j.current_speed)
      .reduce((acc, j) => acc + (Number.parseFloat(j.current_speed) || 0), 0)
    return total > 0 ? `${total.toFixed(1)} MB/s` : "0 MB/s"
  }, [jobs])

  const transcriptActiveCount = useMemo(
    () => transcriptJobs.filter((t) => t.status === "queued" || t.status === "running").length,
    [transcriptJobs],
  )
  const generationActiveCount = useMemo(
    () => generationJobs.filter((g) => g.status === "queued" || g.status === "running").length,
    [generationJobs],
  )
  const activeTotal = activeCount + transcriptActiveCount + generationActiveCount
  // Failures across every queue — the tray's red dot + auto-open trigger.
  const errorCount = useMemo(
    () =>
      downloads.filter((d) => d.status === "failed").length +
      transcriptJobs.filter((t) => t.status === "error").length +
      generationJobs.filter((g) => g.status === "error").length,
    [downloads, transcriptJobs, generationJobs],
  )

  // --- download actions ---
  const addDownload = useCallback(
    async (options: StartDownloadOptions) => {
      const res = await apiStartDownload(options)
      if (res.error) {
        toast.error(res.error)
        return
      }
      toast.success("Ajouté à la file", { description: options.title })
      refreshJobs()
    },
    [refreshJobs],
  )

  // One-gesture capture: start the download immediately with light preview
  // metadata (a derived YouTube thumbnail when possible) so a 'pending' card
  // shows in Mémoire in seconds and enriches in place.
  const capture = useCallback(
    (url: string) => {
      const trimmed = url.trim()
      if (!trimmed) return
      const source = detectSource(trimmed)
      addDownload({
        url: trimmed,
        title: "Capture en cours…",
        thumbnail: youtubeThumb(trimmed),
        quality: settings.defaultQuality,
        format: settings.defaultFormat,
        channel: source,
      })
    },
    [addDownload, settings.defaultQuality, settings.defaultFormat],
  )

  const cancelGeneration = useCallback(
    (id: string) => {
      backend.cancelGenerationJob(id).then(refreshGenerations).catch(() => {})
    },
    [refreshGenerations],
  )

  const clearOverride = useCallback((id: string) => {
    setOverrides((o) => {
      if (!(id in o)) return o
      const next = { ...o }
      delete next[id]
      return next
    })
  }, [])

  // Optimistic control: reflect the target status at once, call the API, then
  // refresh. On failure (incl. 409 invalid transition) roll back + toast.
  const control = useCallback(
    (
      id: string,
      optimistic: DownloadStatus,
      action: () => Promise<{ error?: string }>,
      failMsg: string,
    ) => {
      setOverrides((o) => ({ ...o, [id]: optimistic }))
      action()
        .then((res) => {
          if (res.error) {
            toast.error(res.error)
            clearOverride(id)
          }
          refreshJobs()
        })
        .catch(() => {
          toast.error(failMsg)
          clearOverride(id)
        })
    },
    [clearOverride, refreshJobs],
  )

  const pauseDownload = useCallback(
    (id: string) => control(id, "paused", () => backend.pauseJob(id), "Échec de la mise en pause"),
    [control],
  )
  const resumeDownload = useCallback(
    (id: string) => control(id, "downloading", () => backend.resumeJob(id), "Échec de la reprise"),
    [control],
  )
  const cancelDownload = useCallback(
    (id: string) => control(id, "canceled", () => backend.cancelJob(id), "Échec de l'annulation"),
    [control],
  )
  const retryDownload = useCallback(
    (id: string) => control(id, "queued", () => backend.retryJob(id), "Échec de la relance"),
    [control],
  )

  const removeDownload = useCallback((id: string) => {
    setHidden((h) => new Set(h).add(id))
  }, [])
  const reorderDownloads = useCallback(() => {}, [])

  const cancelTranscript = useCallback(
    (id: string) => {
      backend.cancelTranscriptJob(id).then(refreshTranscripts).catch(() => {})
    },
    [refreshTranscripts],
  )

  const pauseAll = useCallback(() => {
    backend
      .pauseAll()
      .then((r) => {
        refreshJobs()
        toast.info(
          r.paused ? `${r.paused} téléchargement(s) suspendu(s)` : "Aucun téléchargement à suspendre",
        )
      })
      .catch(() => toast.error("Échec de la suspension globale"))
  }, [refreshJobs])

  const resumeAll = useCallback(() => {
    backend
      .resumeAll()
      .then((r) => {
        refreshJobs()
        toast.success(
          r.resumed ? `${r.resumed} téléchargement(s) repris` : "Aucun téléchargement en pause",
        )
      })
      .catch(() => toast.error("Échec de la reprise globale"))
  }, [refreshJobs])

  const clearCompleted = useCallback(() => {
    const done = jobs.filter((j) => j.status === "done").map((j) => j.id)
    setHidden((h) => new Set([...h, ...done]))
    toast.success("Terminés masqués")
  }, [jobs])

  // Every setting goes through here, so one that isn't saved never looks saved.
  const persistSettings = useCallback((b: Parameters<typeof backend.saveSettings>[0]) => {
    backend
      .saveSettings(b)
      .then((saved) => {
        if (!saved.default_quality) throw new Error("not a settings payload") // HTTP error body
        setBset(saved)
      })
      .catch(() =>
        toast.error("Réglage non enregistré", { description: "Le serveur ne l'a pas accepté. Réessayez." }),
      )
  }, [])
  const setMaxConcurrent = useCallback((n: number) => {
    setLocal((l) => ({ ...l, maxConcurrent: n }))
    persistSettings({ max_concurrent: Math.max(1, n) })
  }, [persistSettings])
  const setBandwidthLimit = useCallback((n: number) => {
    setLocal((l) => ({ ...l, bandwidthLimit: n ? String(n) : "" }))
    persistSettings({ bandwidth_limit: n > 0 ? n : 0 })
  }, [persistSettings])

  const updateSettings = useCallback((patch: Partial<Settings>) => {
    setLocal((l) => ({ ...l, ...patch }))
    const b: Record<string, unknown> = {}
    if (patch.defaultQuality) b.default_quality = qualityToBackend(patch.defaultQuality)
    if (patch.defaultFormat) b.default_format = patch.defaultFormat
    if (patch.organizeBySubfolder !== undefined) b.organize = patch.organizeBySubfolder ? "playlist" : "flat"
    if (patch.checkIntervalMinutes) b.watch_interval_minutes = patch.checkIntervalMinutes
    // Media options → backend keys.
    if (patch.subtitles) {
      b.subtitles = !!patch.subtitles.enabled
      b.subtitle_langs = (patch.subtitles.languages || []).join(",") || "fr,en"
      b.embed_subtitles = !!patch.subtitles.embed
    }
    if (patch.embedMetadata !== undefined) b.embed_metadata = patch.embedMetadata
    if (patch.embedThumbnail !== undefined) b.embed_thumbnail = patch.embedThumbnail
    if (patch.embedChapters !== undefined) b.embed_chapters = patch.embedChapters
    if (patch.sponsorBlock !== undefined) b.sponsorblock = patch.sponsorBlock
    if (patch.sponsorBlockMode !== undefined) b.sponsorblock_mode = patch.sponsorBlockMode
    if (patch.downloadArchive !== undefined) b.download_archive = patch.downloadArchive
    if (patch.nfoExport !== undefined) b.nfo_export = patch.nfoExport
    if (Object.keys(b).length) persistSettings(b)
  }, [persistSettings])

  // --- subscription actions ---
  const toggleSubscription = useCallback(
    (id: string) => {
      const w = watches.find((x) => x.id === id)
      if (!w) return
      backend.patchWatch(id, { enabled: !w.enabled }).then(() => refreshWatches())
    },
    [watches, refreshWatches],
  )

  const checkSubscriptionNow = useCallback(
    async (id: string) => {
      if (checking.current.has(id)) return
      checking.current.add(id)
      const w = watches.find((x) => x.id === id)
      toast.loading(`Vérification de ${w?.title ?? "l'abonnement"}…`, { id })
      try {
        await backend.checkWatch(id)
        toast.success("Vérification lancée", { id, description: w?.title })
        setTimeout(() => {
          refreshWatches()
          refreshJobs()
        }, 1500)
      } finally {
        checking.current.delete(id)
      }
    },
    [watches, refreshWatches, refreshJobs],
  )

  const updateSubscription = useCallback(
    (id: string, patch: Partial<Subscription>) => {
      const b: Record<string, unknown> = {}
      if (patch.defaultQuality) b.quality = qualityToBackend(patch.defaultQuality)
      if (patch.defaultFormat) b.format = patch.defaultFormat
      if (patch.checkIntervalMinutes !== undefined)
        b.check_interval_minutes = patch.checkIntervalMinutes
      if (patch.dateAfter !== undefined) b.date_after = patch.dateAfter
      if (patch.podcastFeed !== undefined) b.podcast_feed = patch.podcastFeed
      // Send the whole canonical filters object (the editor holds the full set).
      if (patch.filters) b.filters = filtersToBackend(patch.filters)
      if (Object.keys(b).length) backend.patchWatch(id, b).then(() => refreshWatches())
    },
    [refreshWatches],
  )

  const removeSubscription = useCallback(
    (id: string) => {
      backend.removeWatch(id).then(() => refreshWatches())
      toast.success("Abonnement supprimé")
    },
    [refreshWatches],
  )

  const addSubscription = useCallback(
    (sub: Subscription, opts?: BackfillOptions) => {
      backend
        .addWatch({
          url: sub.url,
          quality: qualityToBackend(sub.defaultQuality),
          format: sub.defaultFormat,
          check_interval_minutes: sub.checkIntervalMinutes,
          backfill: opts?.backfill ?? true,
          subfolder: "",
          date_after: opts?.dateAfter ?? "",
          // Show the name + logo immediately, before the first sync fills them in.
          title: sub.name,
          thumbnail: sub.avatar,
          // Filters apply to the initial backfill too.
          exclude_shorts: sub.filters.excludeShorts,
          exclude_lives: sub.filters.excludeLives,
          filters: filtersToBackend(sub.filters),
        })
        .then((res) => {
          if ((res as { error?: string }).error) {
            toast.error((res as { error?: string }).error!)
            return
          }
          toast.success("Abonnement ajouté", { description: sub.name })
          refreshWatches()
        })
    },
    [refreshWatches],
  )

  const value: StoreValue = {
    downloads,
    subscriptions,
    watchProgress,
    settings,
    maxConcurrent: settings.maxConcurrent,
    bandwidthLimit: Number(settings.bandwidthLimit) || 0,
    globalPaused: pausedCount > 0,
    pausedCount,
    restoredCount,
    dismissRestored,
    digestNewCount,
    refreshDigestCount,
    activeCount,
    transcriptJobs,
    transcriptActiveCount,
    cancelTranscript,
    generationJobs,
    generationActiveCount,
    cancelGeneration,
    activeTotal,
    errorCount,
    totalSpeed,
    addDownload,
    capture,
    pauseDownload,
    resumeDownload,
    cancelDownload,
    retryDownload,
    removeDownload,
    reorderDownloads,
    clearCompleted,
    pauseAll,
    resumeAll,
    setMaxConcurrent,
    setBandwidthLimit,
    updateSettings,
    toggleSubscription,
    checkSubscriptionNow,
    updateSubscription,
    removeSubscription,
    addSubscription,
  }

  return <StoreContext.Provider value={value}>{children}</StoreContext.Provider>
}

export function useStore() {
  const ctx = useContext(StoreContext)
  if (!ctx) throw new Error("useStore must be used within StoreProvider")
  return ctx
}
