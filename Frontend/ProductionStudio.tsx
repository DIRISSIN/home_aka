import { useState, useRef, useEffect, useMemo } from "react";
import {
  Play, Pause, Volume2, Globe, CheckCircle2,
  ShieldAlert, Activity, Hash, FileAudio,
  ChevronRight, BarChart3, AlertTriangle,
  Image as ImageIcon, Loader2, Download,
  RefreshCw, Upload, Copy, FolderKanban, Scissors, Clock,
} from "lucide-react";
import { useToast } from "@/hooks/use-toast";
import { useNavigate, useParams } from "react-router-dom";
import { useAuth } from "@/contexts/AuthContext";
import CryptoBackground from "@/components/CryptoBackground";
import TerminalShell from "@/components/layout/TerminalShell";
import { supabaseProduction as supabase } from "@/integrations/supabase/production-client";
import { Skeleton } from "@/components/ui/skeleton";

interface ReadyScript {
  id: string;
  topic: string;
  created_at: string;
  status: string;
  script_content?: string | null;
  b_roll_content?: string | null;
  suggested_titles?: string | null;
  video_description?: string | null;
  seo_tags?: string | null;
  red_team_report?: string | null;
  language?: string | null;
  target_languages?: string | null;
  user_id?: string | null;
}

// Map full language names to short 2-letter codes used across the studio.
const LANG_NAME_TO_CODE: Record<string, string> = {
  english: "EN", polish: "PL", german: "DE", spanish: "ES",
  french: "FR", italian: "IT", portuguese: "PT", dutch: "NL",
  ukrainian: "UA", russian: "RU", japanese: "JA", chinese: "ZH",
};
const toLangCode = (name?: string | null): string => {
  if (!name) return "";
  const k = name.trim().toLowerCase();
  if (LANG_NAME_TO_CODE[k]) return LANG_NAME_TO_CODE[k];
  // Already a code? Uppercase it. Otherwise take first 2 letters.
  return name.trim().slice(0, 2).toUpperCase();
};

const formatShortDate = (iso: string) => {
  try {
    return new Date(iso).toLocaleDateString(undefined, {
      month: "short",
      day: "2-digit",
      year: "2-digit",
    });
  } catch {
    return "—";
  }
};

const splitScriptIntoChunks = (text: string): string[] => {
  if (!text || !text.trim()) return [];
  const blocks = text
    .split(/\n\s*\n+/)
    .map((s) => s.trim())
    .filter(Boolean);
  return blocks.length > 0 ? blocks : [text.trim()];
};

// Parse the b_roll_content text/JSON blob into a structured list of frames.
const parseBrollContent = (raw: string | null | undefined): VisualAsset[] => {
  if (!raw || !raw.trim()) return [];

  // 1) Try JSON first
  try {
    const parsed = JSON.parse(raw);
    const arr = Array.isArray(parsed)
      ? parsed
      : Array.isArray(parsed?.scenes)
      ? parsed.scenes
      : Array.isArray(parsed?.chunks)
      ? parsed.chunks.flatMap((c: any, ci: number) =>
          (Array.isArray(c?.shots) ? c.shots : []).map((s: any, si: number) => ({
            ...s,
            chunk_index: ci,
            shot_index: si,
          })),
        )
      : null;

    if (arr) {
      // Track shot index per chunk for items that only declare chunk_index
      const shotCounters: Record<number, number> = {};
      return arr.map((item: any, idx: number) => {
        const chunk_index = Number.isFinite(item.chunk_index)
          ? Number(item.chunk_index)
          : Number.isFinite(item.chunk)
          ? Number(item.chunk)
          : 0;
        const shot_index = Number.isFinite(item.shot_index)
          ? Number(item.shot_index)
          : (shotCounters[chunk_index] = (shotCounters[chunk_index] ?? -1) + 1);
        return {
          scene_id: String(item.scene_id ?? item.id ?? idx + 1),
          image_prompt: String(item.image_prompt ?? item.prompt ?? item.description ?? ""),
          image_url: String(item.image_url ?? item.file ?? item.path ?? ""),
          chunk_index,
          shot_index,
        };
      });
    }
  } catch {
    /* fall through to text parsing */
  }

  // 2) Plain text: blank-line separated chunks; each non-empty line within = a shot
  const chunks = raw
    .split(/\n\s*\n+/)
    .map((c) => c.trim())
    .filter(Boolean);

  const out: VisualAsset[] = [];
  chunks.forEach((chunk, ci) => {
    const shots = chunk
      .split(/\n+/)
      .map((s) => s.trim())
      .filter(Boolean);
    shots.forEach((line, si) => {
      const sceneMatch = line.match(/scene\s*(\d+)/i);
      out.push({
        scene_id: sceneMatch ? sceneMatch[1] : `${ci + 1}.${si + 1}`,
        image_prompt: line.replace(/^scene\s*\d+[:.-]\s*/i, "").trim(),
        image_url: "",
        chunk_index: ci,
        shot_index: si,
      });
    });
  });
  return out;
};

const mapRowToProductionData = (row: ReadyScript): ProductionData => {
  return {
    id: row.id,
    script_id: row.id,
    status: row.status || "ready",
  };
};

// --- Types ---
interface AuditMetrics {
  native_fluency_score: number;
  financial_accuracy_score: number;
  tts_clean: boolean;
  auto_fixes_applied: number;
  failure_reasons?: string;
}

interface VisualAsset {
  image_url: string;
  image_prompt: string;
  scene_id: string;
  chunk_index: number;
  shot_index: number;
}

interface LocalizedAsset {
  language: string;
  script: string[];
  audio_url: string[];
  seo_tags: string[] | string;
  audit_metrics?: AuditMetrics;
  visual_assets?: VisualAsset[];
}

interface ProductionData {
  id: string;
  script_id: string;
  status: string;
  main_audio_url?: string;
}

interface AlignmentPayload {
  full_audio_duration_seconds: number;
  shorts_cuts: { start_time: number; end_time: number }[];
  overlay_triggers: { word: string; trigger_time: number }[];
  warnings?: string[];
}

const MARKER_SPLIT_RE = /(<<<\s*SHORTS?\s+(?:START|END)\s*>>>)/gi;
const MARKER_TOKEN_RE = /<<<\s*SHORTS?\s+(?:START|END)\s*>>>/i;

const parseAlignmentPayload = (raw: unknown): AlignmentPayload | null => {
  if (!raw) return null;
  let value: any = raw;
  if (typeof raw === "string") {
    try {
      value = JSON.parse(raw);
    } catch {
      return null;
    }
  }
  if (!value || typeof value !== "object") return null;
  const cuts = Array.isArray(value.shorts_cuts) ? value.shorts_cuts : [];
  const triggers = Array.isArray(value.overlay_triggers) ? value.overlay_triggers : [];
  const duration = Number(value.full_audio_duration_seconds);
  if (!Number.isFinite(duration) && cuts.length === 0 && triggers.length === 0) return null;
  return {
    full_audio_duration_seconds: Number.isFinite(duration) ? duration : 0,
    shorts_cuts: cuts
      .map((c: any) => ({
        start_time: Number(c?.start_time),
        end_time: Number(c?.end_time),
      }))
      .filter((c: { start_time: number; end_time: number }) =>
        Number.isFinite(c.start_time) && Number.isFinite(c.end_time)
      ),
    overlay_triggers: triggers
      .map((t: any) => ({
        word: String(t?.word ?? ""),
        trigger_time: Number(t?.trigger_time),
      }))
      .filter((t: { word: string; trigger_time: number }) =>
        t.word && Number.isFinite(t.trigger_time)
      ),
    warnings: Array.isArray(value.warnings)
      ? value.warnings.map((w: unknown) => String(w))
      : [],
  };
};

const formatClock = (seconds: number) => {
  if (!Number.isFinite(seconds) || seconds < 0) return "—";
  const m = Math.floor(seconds / 60);
  const s = seconds - m * 60;
  return `${String(m).padStart(2, "0")}:${s.toFixed(2).padStart(5, "0")}`;
};

const ScriptWithMarkers = ({ text }: { text: string }) => {
  const parts = text.split(MARKER_SPLIT_RE);
  return (
    <>
      {parts.map((part, i) =>
        MARKER_TOKEN_RE.test(part) ? (
          <span
            key={`${i}-${part}`}
            className="mx-1 inline-flex items-center rounded-md border border-amber-400/40 bg-amber-500/10 px-1.5 py-0.5 font-mono text-[11px] uppercase tracking-wider text-amber-300"
          >
            {part}
          </span>
        ) : (
          <span key={`${i}-${part.slice(0, 12)}`}>{part}</span>
        )
      )}
    </>
  );
};

// --- Inline Audio Player ---
// Accepts a raw `src` URL. If missing, show a clean "TTS Pending Render..." UI.
const InlineAudioPlayer = ({
  src,
  label,
}: {
  src?: string | null;
  label: string;
}) => {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [audioError, setAudioError] = useState(false);
  const [progress, setProgress] = useState(0);

  // Reset transient state when src changes (e.g. language switch)
  useEffect(() => {
    setIsPlaying(false);
    setIsLoading(false);
    setAudioError(false);
    setProgress(0);
  }, [src]);

  // Pause playback if the player unmounts mid-stream
  useEffect(() => {
    const audio = audioRef.current;
    return () => {
      if (audio) {
        audio.pause();
        audio.removeAttribute("src");
        audio.load();
      }
    };
  }, []);

  if (!src) {
    // Render placeholder for missing audio (TTS pending)
    return (
      <div className="flex items-center gap-3 p-3 rounded-xl glass-panel border border-amber-500/20 bg-amber-500/[0.03]">
        <div className="w-10 h-10 rounded-full bg-amber-500/10 border border-amber-500/30 text-amber-400 flex items-center justify-center shrink-0">
          <FileAudio className="w-4 h-4" />
        </div>
        <div className="flex-1 min-w-0">
          <div className="text-xs font-mono uppercase tracking-widest text-amber-400/90">
            TTS Pending Render...
          </div>
          <div className="text-[10px] font-mono text-muted-foreground truncate">{label}</div>
        </div>
      </div>
    );
  }

  const togglePlay = () => {
    const a = audioRef.current;
    if (!a || audioError) return;
    if (isPlaying) {
      a.pause();
      setIsPlaying(false);
    } else {
      setIsLoading(true);
      a.play().then(() => setIsPlaying(true)).catch(() => {
        setAudioError(true);
        setIsLoading(false);
      });
    }
  };

  const handleTimeUpdate = () => {
    const a = audioRef.current;
    if (!a) return;
    setProgress((a.currentTime / a.duration) * 100 || 0);
  };

  if (audioError) {
    return (
      <div className="flex items-center gap-3 p-3 rounded-xl glass-panel border border-red-500/30 bg-red-500/5">
        <div className="w-10 h-10 rounded-full bg-red-500/10 border border-red-500/40 text-red-400 flex items-center justify-center shrink-0">
          <AlertTriangle className="w-4 h-4" />
        </div>
        <div className="flex-1 min-w-0">
          <div className="text-xs font-mono uppercase tracking-widest text-red-400">
            Audio Missing
          </div>
          <div className="text-[10px] font-mono text-muted-foreground truncate">{label}</div>
        </div>
      </div>
    );
  }

  return (
    <div className="flex items-center gap-3 p-3 rounded-xl glass-panel border border-white/5">
      <button
        onClick={togglePlay}
        className="w-10 h-10 rounded-full bg-primary/10 border border-primary/30 text-primary flex items-center justify-center hover:bg-primary/20 transition shrink-0"
        aria-label={isPlaying ? "Pause" : "Play"}
      >
        {isLoading ? (
          <Loader2 className="animate-spin w-3 h-3" />
        ) : isPlaying ? (
          <Pause className="w-4 h-4" />
        ) : (
          <Play className="w-4 h-4 ml-0.5" />
        )}
      </button>
      <div className="flex-1 min-w-0">
        <div className="flex items-center justify-between text-xs text-muted-foreground mb-1.5">
          <span className="truncate font-mono">{label}</span>
          <Volume2 className="w-3.5 h-3.5 shrink-0 ml-2" />
        </div>
        <div className="h-1.5 rounded-full bg-white/5 overflow-hidden">
          <div className="h-full bg-primary transition-all duration-200" style={{ width: `${progress}%` }} />
        </div>
      </div>
      <audio
        ref={audioRef}
        src={src || undefined}
        onLoadedData={() => setIsLoading(false)}
        onWaiting={() => setIsLoading(true)}
        onPlaying={() => setIsLoading(false)}
        onTimeUpdate={handleTimeUpdate}
        onError={() => { setAudioError(true); setIsLoading(false); setIsPlaying(false); }}
        onEnded={() => { setIsPlaying(false); setProgress(0); }}
        preload="none"
      />
    </div>
  );
};

// --- Main Production Studio ---
const ProductionStudio = ({ currentScriptId }: { currentScriptId?: string }) => {
  const { signOut } = useAuth();
  const navigate = useNavigate();
  const { id: routeId } = useParams<{ id: string }>();
  const { toast } = useToast();

  // CRITICAL: assetsData is now the single source for 'autotube_assets' row
  const [assetsData, setAssetsData] = useState<any>(null);

  const [availableScripts, setAvailableScripts] = useState<ReadyScript[]>([]);
  const [activeScriptId, setActiveScriptId] = useState<string | null>(
    currentScriptId ?? routeId ?? null,
  );

  const [data, setData] = useState<ProductionData | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [activeLang, setActiveLang] = useState<string>("");
  const [activeTab, setActiveTab] = useState<"visuals" | "audio">("visuals");
  const [assetStatuses, setAssetStatuses] = useState<
    Record<number, "pending" | "approved" | "rejected" | "regenerating">
  >({});
  const [bucketImages, setBucketImages] = useState<string[]>([]);
  const [isLoadingImages, setIsLoadingImages] = useState<boolean>(false);
  const [isLoadingAssets, setIsLoadingAssets] = useState<boolean>(false);
  const mockRegenTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (mockRegenTimeoutRef.current) clearTimeout(mockRegenTimeoutRef.current);
    };
  }, []);

  // Fetch b-roll images per script as before
  useEffect(() => {
    if (!activeScriptId) {
      setBucketImages([]);
      return;
    }
    let cancelled = false;
    const fetchImages = async () => {
      setIsLoadingImages(true);
      const { data, error: imgErr } = await supabase.storage
        .from("b_roll_library")
        .list(activeScriptId, { limit: 200 });
      if (imgErr) {
        console.error("Failed to list b_roll_library:", imgErr);
        if (!cancelled) setBucketImages([]);
      } else {
        const jpgs = (data || [])
          .map((f) => f.name)
          .filter((n) => n.toLowerCase().endsWith(".jpg"));
        const sorted = jpgs
          .map((name) => {
            const m = name.match(/ch_(\d+)_shot_(\d+)/i);
            return {
              name,
              chunk: m ? parseInt(m[1], 10) : Number.MAX_SAFE_INTEGER,
              shot: m ? parseInt(m[2], 10) : Number.MAX_SAFE_INTEGER,
            };
          })
          .sort((a, b) => (a.chunk - b.chunk) || (a.shot - b.shot))
          .map((x) => x.name);
        if (!cancelled) setBucketImages(sorted);
      }
      if (!cancelled) setIsLoadingImages(false);
    };
    fetchImages();
    return () => { cancelled = true; };
  }, [activeScriptId]);

  // CRITICAL: Fetch full assetsData for this scriptId (JSONB columns etc)
  useEffect(() => {
    if (!activeScriptId) {
      setAssetsData(null);
      return;
    }
    let cancelled = false;
    const fetchAssets = async () => {
      setIsLoadingAssets(true);
      const { data: assetRow, error: assetsErr } = await supabase
        .from("autotube_assets")
        .select("*")
        .eq("script_id", activeScriptId)
        .maybeSingle();
      if (assetsErr) {
        console.error("Failed to fetch autotube_assets:", assetsErr);
        if (!cancelled) setAssetsData(null);
      } else {
        if (!cancelled) setAssetsData(assetRow || null);
      }
      if (!cancelled) setIsLoadingAssets(false);
    };
    fetchAssets();
    return () => { cancelled = true; };
  }, [activeScriptId]);

  // The selected script row from assetsData+scriptId
  const activeScriptRow = useMemo(
    () => availableScripts.find((r) => r.id === activeScriptId) || null,
    [availableScripts, activeScriptId],
  );

  // Languages as before, but from possible assetsData.localized_assets too:
  const availableLanguages = useMemo<string[]>(() => {
    const list: string[] = [];
    if (activeScriptRow) {
      const main = toLangCode(activeScriptRow.language);
      if (main) list.push(main);
      (activeScriptRow.target_languages || "")
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean)
        .forEach((n) => {
          const code = toLangCode(n);
          if (code && !list.includes(code)) list.push(code);
        });
    }
    if (assetsData && Array.isArray(assetsData.localized_assets)) {
      assetsData.localized_assets.forEach((la: any) => {
        const code = toLangCode(la?.language);
        if (code && !list.includes(code)) list.push(code);
      });
    } else if (assetsData && typeof assetsData.localized_assets === "string") {
      try {
        const locArr = JSON.parse(assetsData.localized_assets);
        (Array.isArray(locArr) ? locArr : [locArr]).forEach((la: any) => {
          const code = toLangCode(la?.language);
          if (code && !list.includes(code)) list.push(code);
        });
      } catch {
        // Ignore malformed localized_assets JSON
      }
    }
    return list;
  }, [activeScriptRow, assetsData]);

  const mainLangCode = availableLanguages[0] || "";

  // Keep `activeLang` in sync with the available languages of the active project.
  useEffect(() => {
    if (availableLanguages.length === 0) return;
    if (!availableLanguages.includes(activeLang)) {
      setActiveLang(availableLanguages[0]);
    }
  }, [availableLanguages, activeLang]);

  // CRITICAL: Memo for audio & script logic
  const currentChunks = useMemo<string[]>(() => {
    if (!assetsData || !activeLang) return [];
    if (activeLang === mainLangCode) {
      // Main path: parse main_assets_chunks (may be object, JSON string, or array)
      let arr: any[] = [];
      if (typeof assetsData.main_assets_chunks === "string") {
        try {
          arr = JSON.parse(assetsData.main_assets_chunks);
        } catch {
          arr = [];
        }
      } else if (Array.isArray(assetsData.main_assets_chunks)) {
        arr = assetsData.main_assets_chunks;
      } else if (
        typeof assetsData.main_assets_chunks === "object" &&
        assetsData.main_assets_chunks !== null
      ) {
        // If it's stored as an object, try to get its values
        arr = Object.values(assetsData.main_assets_chunks);
      }
      return Array.isArray(arr)
        ? arr.map((x) => String(x ?? "").trim()).filter(Boolean)
        : [];
    } else {
      // Other/localized: parse for matching language
      let localized: any[] = [];
      if (typeof assetsData.localized_assets === "string") {
        try {
          const arr = JSON.parse(assetsData.localized_assets);
          localized = Array.isArray(arr) ? arr : [arr];
        } catch {
          localized = [];
        }
      } else if (Array.isArray(assetsData.localized_assets)) {
        localized = assetsData.localized_assets;
      }
      const match = localized.find((la: any) => toLangCode(la?.language) === activeLang);
      if (!match) return [];
      let chunks: any[] = [];
      if (typeof match.script === "string") {
        try { chunks = JSON.parse(match.script); } catch { chunks = [match.script]; }
      } else if (Array.isArray(match.script)) {
        chunks = match.script;
      }
      return chunks.map((c) => String(c ?? "").trim()).filter(Boolean);
    }
  }, [assetsData, activeLang, mainLangCode]);

  const currentAudioUrls = useMemo<string[]>(() => {
    if (!assetsData || !activeLang) return [];
    if (activeLang === mainLangCode) {
      return assetsData.main_audio_url
        ? assetsData.main_audio_url.split(",").map((s: string) => s.trim()).filter(Boolean)
        : [];
    } else {
      let localized: any[] = [];
      if (typeof assetsData.localized_assets === "string") {
        try {
          const arr = JSON.parse(assetsData.localized_assets);
          localized = Array.isArray(arr) ? arr : [arr];
        } catch {
          localized = [];
        }
      } else if (Array.isArray(assetsData.localized_assets)) {
        localized = assetsData.localized_assets;
      }
      const match = localized.find((la: any) => toLangCode(la?.language) === activeLang);
      if (!match) return [];
      let urls: any[] = [];
      if (typeof match.audio_url === "string") {
        try { urls = JSON.parse(match.audio_url); } catch { urls = [match.audio_url]; }
      } else if (Array.isArray(match.audio_url)) {
        urls = match.audio_url;
      }
      return urls.map((u) => String(u ?? "").trim()).filter(Boolean);
    }
  }, [assetsData, activeLang, mainLangCode]);

  const alignmentPayload = useMemo<AlignmentPayload | null>(() => {
    if (!assetsData) return null;
    return (
      parseAlignmentPayload(assetsData.alignment_payload) ||
      parseAlignmentPayload(assetsData.audio_alignment) ||
      parseAlignmentPayload(assetsData.word_alignment)
    );
  }, [assetsData]);

  // Compute "activeAsset" for visuals panel.
  const activeAsset = useMemo(() => {
    if (!activeScriptRow || !activeLang) return null;
    return {
      language: activeLang,
      script: currentChunks,
      visual_assets: parseBrollContent(activeScriptRow.b_roll_content),
      seo_tags: activeScriptRow.seo_tags || "",
      audio_url: currentAudioUrls,
    };
  }, [activeScriptRow, activeLang, currentChunks, currentAudioUrls]);

  // Initialize QA statuses when the active locale changes
  useEffect(() => {
    if (activeAsset?.visual_assets) {
      const initial: Record<number, "pending" | "approved" | "rejected" | "regenerating"> = {};
      activeAsset.visual_assets.forEach((_, idx) => {
        initial[idx] = "pending";
      });
      setAssetStatuses(initial);
    } else {
      setAssetStatuses({});
    }
  }, [activeAsset]);

  const handleApprove = (idx: number) => {
    setAssetStatuses((prev) => ({ ...prev, [idx]: "approved" }));
  };

  const handleReject = async (idx: number, img: VisualAsset) => {
    setAssetStatuses((prev) => ({ ...prev, [idx]: "regenerating" }));
    toast({
      title: `Mock: Regeneration requested for Scene ${img.scene_id}`,
    });
    // Mock API request — replace with real fetch once backend webhook is ready
    await new Promise<void>((resolve) => {
      if (mockRegenTimeoutRef.current) clearTimeout(mockRegenTimeoutRef.current);
      mockRegenTimeoutRef.current = setTimeout(resolve, 2000);
    });
    if (!mountedRef.current) return;
    setAssetStatuses((prev) => ({ ...prev, [idx]: "pending" }));
  };

  const handleRegenerate = (idx: number) => {
    setAssetStatuses((prev) => ({ ...prev, [idx]: "regenerating" }));
    if (mockRegenTimeoutRef.current) clearTimeout(mockRegenTimeoutRef.current);
    mockRegenTimeoutRef.current = setTimeout(() => {
      if (!mountedRef.current) return;
      setAssetStatuses((prev) => ({ ...prev, [idx]: "pending" }));
    }, 3000);
  };

  // Fetch all ready scripts
  useEffect(() => {
    let cancelled = false;
    const fetchReadyScripts = async () => {
      setIsLoading(true);
      setError(null);
      try {
        const { data: rows, error: supabaseError } = await (supabase as any)
          .from("autotube_scripts")
          .select(
            "id, topic, created_at, status, script_content, b_roll_content, suggested_titles, video_description, seo_tags, red_team_report, language, target_languages, user_id",
          )
          .eq("status", "ready")
          .order("created_at", { ascending: false });

        if (supabaseError) throw supabaseError;
        if (cancelled) return;

        const list: ReadyScript[] = Array.isArray(rows) ? rows : [];
        setAvailableScripts(list);

        if (list.length === 0) {
          setError("No ready scripts found in the matrix.");
          setData(null);
          return;
        }

        const desiredId = currentScriptId ?? routeId ?? activeScriptId;
        const picked =
          (desiredId && list.find((r) => r.id === desiredId)) || list[0];

        setActiveScriptId(picked.id);
        setData(mapRowToProductionData(picked));
        // activeLang is initialized by the `availableLanguages` sync effect.
      } catch (err: any) {
        if (!cancelled) {
          setError(err.message || "Failed to initialize Production Studio.");
        }
      } finally {
        if (!cancelled) setIsLoading(false);
      }
    };
    fetchReadyScripts();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentScriptId, routeId]);

  // Switch active project locally without refetching
  const handleSelectScript = (id: string) => {
    const row = availableScripts.find((r) => r.id === id);
    if (!row) return;
    setActiveScriptId(id);
    setData(mapRowToProductionData(row));
  };

  const handleSignOut = async () => {
    await signOut();
    navigate("/login");
  };

  if (isLoading) {
    return (
      <div className="min-h-screen bg-background relative flex flex-col items-center justify-center">
        <CryptoBackground />
        <Loader2 className="w-10 h-10 text-primary animate-spin relative z-10" />
        <h2 className="mt-4 text-lg font-display tracking-widest text-foreground relative z-10">Initializing Studio...</h2>
        <p className="text-xs text-muted-foreground font-mono relative z-10">Fetching rendering pipeline data.</p>
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="min-h-screen bg-background relative flex items-center justify-center px-4">
        <CryptoBackground />
        <div className="relative z-10 glass-panel border border-destructive/30 rounded-2xl p-8 max-w-md text-center">
          <AlertTriangle className="w-10 h-10 text-destructive mx-auto mb-3" />
          <h2 className="text-xl font-bold text-foreground mb-2">Matrix Error</h2>
          <p className="text-sm text-muted-foreground mb-6">{error}</p>
          <button
            onClick={() => window.location.reload()}
            className="px-6 py-2 bg-primary/20 text-primary border border-primary/50 font-bold rounded-lg hover:bg-primary/40 transition-all"
          >
            Reboot System
          </button>
        </div>
      </div>
    );
  }

  return (
    <TerminalShell
      active="studio"
      subtitle="PRODUCTION STUDIO · RENDERING PIPELINE"
      onSignOut={handleSignOut}
    >
        {/* Pipeline toolbar */}
        <div className="glass-panel px-4 sm:px-5 py-3 mb-6 flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-wrap items-center gap-4 text-xs font-mono">
            <span className="inline-flex items-center gap-2 text-primary">
              <span className="w-2 h-2 rounded-full bg-primary animate-pulse shadow-neon" />
              {data.status.replace(/_/g, " ")}
            </span>
            <span className="text-muted-foreground">
              ID: <span className="text-foreground tabular-nums">{data.script_id?.split("-")[0]}</span>
            </span>
          </div>
          <div className="flex items-center gap-2">
            <button type="button" className="inline-flex items-center gap-1.5 px-4 py-2 rounded-sm text-xs font-mono font-bold uppercase tracking-wider bg-white/5 border border-white/10 text-foreground hover:border-primary/40 hover:shadow-neon transition">
              <Download className="w-3.5 h-3.5" /> Pull Assets
            </button>
          </div>
        </div>

        {/* Workspace */}
        <div className="grid grid-cols-1 lg:grid-cols-4 gap-6">
          {/* Sidebar */}
          <aside className="lg:col-span-1 flex flex-col gap-6">
            {/* Project Switcher */}
            <div>
              <h3 className="flex items-center gap-2 text-xs font-mono uppercase tracking-widest text-muted-foreground mb-3">
                <FolderKanban className="w-4 h-4" /> Projects
                <span className="ml-auto text-[10px] text-muted-foreground/70">
                  {availableScripts.length} ready
                </span>
              </h3>
              <div className="flex flex-col gap-1.5 max-h-64 overflow-y-auto pr-1">
                {availableScripts.length === 0 ? (
                  <p className="text-[11px] font-mono text-muted-foreground px-1">
                    No ready scripts.
                  </p>
                ) : (
                  availableScripts.map((s) => {
                    const isActive = s.id === activeScriptId;
                    return (
                      <button
                        key={s.id}
                        onClick={() => handleSelectScript(s.id)}
                        className={`text-left px-3 py-2 rounded-lg border transition-all duration-200 ${
                          isActive
                            ? "bg-primary/10 border-primary/60 text-primary shadow-[0_0_15px_-5px_hsl(var(--primary)/0.3)]"
                            : "border-white/5 bg-white/[0.02] text-muted-foreground hover:bg-white/5 hover:text-foreground"
                        }`}
                      >
                        <div className="text-xs font-semibold truncate">
                          {s.topic || "Untitled"}
                        </div>
                        <div className="text-[10px] font-mono opacity-70 mt-0.5">
                          {formatShortDate(s.created_at)} · {s.id.split("-")[0]}
                        </div>
                      </button>
                    );
                  })
                )}
              </div>
            </div>

            <div>
              <h3 className="flex items-center gap-2 text-xs font-mono uppercase tracking-widest text-muted-foreground mb-3">
                <Globe className="w-4 h-4" /> Localization
              </h3>
              <div className="flex flex-col gap-2">
                {availableLanguages.length === 0 ? (
                  <p className="text-[11px] font-mono text-muted-foreground px-1">
                    No languages configured.
                  </p>
                ) : (
                  availableLanguages.map((lang) => (
                    <button
                      key={lang}
                      onClick={() => setActiveLang(lang)}
                      className={`flex items-center justify-between px-3 py-2.5 rounded-lg border transition-all duration-300 ${
                        activeLang === lang
                          ? "bg-primary/10 border-primary shadow-[0_0_15px_-5px_hsl(var(--primary)/0.3)] text-primary"
                          : "border-transparent text-muted-foreground hover:bg-white/5 hover:text-foreground"
                      }`}
                    >
                      <span className="font-mono font-bold">
                        {lang}
                        {lang === mainLangCode && (
                          <span className="ml-2 text-[9px] uppercase tracking-widest opacity-60">main</span>
                        )}
                      </span>
                      {activeLang === lang && <ChevronRight className="w-4 h-4" />}
                    </button>
                  ))
                )}
              </div>
            </div>

            <div>
              <h3 className="flex items-center gap-2 text-xs font-mono uppercase tracking-widest text-muted-foreground mb-3">
                <Hash className="w-4 h-4" /> Inspect Module
              </h3>
              <div className="flex flex-col gap-2">
                <button
                  onClick={() => setActiveTab("visuals")}
                  className={`flex items-center gap-3 px-3 py-2.5 rounded-lg border transition-all ${
                    activeTab === "visuals"
                      ? "bg-white/10 border-white/20 text-foreground"
                      : "border-transparent text-muted-foreground hover:bg-white/5"
                  }`}
                >
                  <ImageIcon className="w-4 h-4" /> Visual Assets
                </button>
                <button
                  onClick={() => setActiveTab("audio")}
                  className={`flex items-center gap-3 px-3 py-2.5 rounded-lg border transition-all ${
                    activeTab === "audio"
                      ? "bg-white/10 border-white/20 text-foreground"
                      : "border-transparent text-muted-foreground hover:bg-white/5"
                  }`}
                >
                  <FileAudio className="w-4 h-4" /> Audio &amp; Script
                </button>
              </div>
            </div>
          </aside>

          {/* Main area */}
          <section className="lg:col-span-3">
            {activeAsset ? (
              <div className="flex flex-col gap-6">
                {activeTab === "visuals" && (
                  <div className="glass-panel border border-white/5 rounded-2xl p-6">
                    <div className="flex items-center justify-between mb-4">
                      <h2 className="text-lg font-bold text-foreground">Visual Asset Grid</h2>
                      <span className="text-[10px] font-mono px-2.5 py-1 rounded-full bg-primary/10 text-primary border border-primary/20">
                        TOTAL: {bucketImages.length} FRAMES
                      </span>
                    </div>

                    {isLoadingImages ? (
                      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3">
                        {Array.from({ length: 12 }).map((_, i) => (
                          <Skeleton key={i} className="aspect-square rounded-xl bg-white/[0.03]" />
                        ))}
                      </div>
                    ) : bucketImages.length > 0 ? (
                      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3">
                        {bucketImages.map((fileName, idx) => {
                          const status = assetStatuses[idx] || "pending";
                          const borderClass =
                            status === "approved"
                              ? "border-2 border-emerald-500/60 shadow-[0_0_20px_-5px_rgba(16,185,129,0.25)]"
                              : status === "rejected"
                              ? "border-2 border-red-500/60"
                              : status === "regenerating"
                              ? "border border-white/10 opacity-60 animate-pulse"
                              : "border border-white/10";

                          const resolvedUrl = supabase.storage
                            .from("b_roll_library")
                            .getPublicUrl(`${activeScriptId}/${fileName}`).data.publicUrl;

                          const match = fileName.match(/ch_(\d+)_shot_(\d+)/i);
                          const sceneLabel = match ? `${match[1]}.${match[2]}` : String(idx + 1);
                          const promptFromMeta =
                            activeAsset.visual_assets?.[idx]?.image_prompt || fileName;
                          const imgStub: VisualAsset = {
                            scene_id: sceneLabel,
                            image_prompt: promptFromMeta,
                            image_url: resolvedUrl,
                            chunk_index: match ? parseInt(match[1], 10) : 0,
                            shot_index: match ? parseInt(match[2], 10) : idx,
                          };

                          return (
                            <div
                              key={fileName}
                              className={`group relative aspect-square rounded-xl overflow-hidden bg-white/[0.02] transition-all duration-300 ${borderClass}`}
                            >
                              <img
                                src={resolvedUrl}
                                alt={promptFromMeta}
                                loading="lazy"
                                className="w-full h-full object-cover transition-transform duration-500 group-hover:scale-105"
                                onError={(e) => {
                                  const el = e.currentTarget;
                                  el.style.display = "none";
                                  const parent = el.parentElement;
                                  if (parent && !parent.querySelector("[data-fallback]")) {
                                    const fb = document.createElement("div");
                                    fb.setAttribute("data-fallback", "true");
                                    fb.className =
                                      "absolute inset-0 flex flex-col items-center justify-center gap-2 p-3 text-center bg-white/[0.02]";
                                    fb.innerHTML = `
                                      <div class="text-[10px] font-mono uppercase tracking-widest text-primary/80">SCENE ${sceneLabel}</div>
                                      <div class="text-[11px] leading-snug text-muted-foreground line-clamp-5">${(promptFromMeta || "Frame pending render").replace(/</g, "&lt;")}</div>
                                      <div class="text-[9px] font-mono uppercase tracking-widest text-amber-400/80 mt-1">awaiting render</div>
                                    `;
                                    parent.appendChild(fb);
                                  }
                                }}
                              />

                              {/* Hover overlay: QA actions + metadata */}
                              <div className="absolute inset-0 bg-gradient-to-t from-black/90 via-black/50 to-black/30 opacity-0 group-hover:opacity-100 transition-opacity duration-300 flex flex-col justify-between p-3">
                                <div className="flex items-center justify-center gap-2 pt-2">
                                  <button
                                    onClick={() => handleApprove(idx)}
                                    title="Approve"
                                    className={`w-8 h-8 rounded-full flex items-center justify-center border transition-all backdrop-blur ${
                                      status === "approved"
                                        ? "bg-emerald-500/30 border-emerald-500/60 text-emerald-400"
                                        : "bg-white/10 border-white/20 text-white/80 hover:bg-emerald-500/20 hover:border-emerald-500/40 hover:text-emerald-300"
                                    }`}
                                  >
                                    <CheckCircle2 className="w-4 h-4" />
                                  </button>
                                  <button
                                    onClick={() => handleReject(idx, imgStub)}
                                    title="Reject"
                                    className={`w-8 h-8 rounded-full flex items-center justify-center border transition-all backdrop-blur ${
                                      status === "rejected"
                                        ? "bg-red-500/30 border-red-500/60 text-red-400"
                                        : "bg-white/10 border-white/20 text-white/80 hover:bg-red-500/20 hover:border-red-500/40 hover:text-red-300"
                                    }`}
                                  >
                                    <RefreshCw className="w-4 h-4" />
                                  </button>
                                  <button
                                    onClick={() => handleRegenerate(idx)}
                                    title="Upload"
                                    className="w-8 h-8 rounded-full flex items-center justify-center bg-white/10 border border-white/20 text-white/80 backdrop-blur hover:bg-primary/20 hover:border-primary/40 hover:text-primary transition-all"
                                  >
                                    <Upload className="w-4 h-4" />
                                  </button>
                                </div>

                                <div>
                                  <span className="text-[10px] font-mono text-primary uppercase tracking-widest">
                                    SCENE: {sceneLabel}
                                  </span>
                                  <p className="text-[11px] text-foreground/90 line-clamp-3 mt-1">
                                    {promptFromMeta}
                                  </p>
                                </div>
                              </div>

                              {status === "regenerating" && (
                                <div className="absolute inset-0 z-20 flex flex-col items-center justify-center gap-3 bg-black/70 backdrop-blur-sm rounded-xl">
                                  <Loader2 className="w-8 h-8 text-primary animate-spin" />
                                  <span className="text-[10px] font-mono uppercase tracking-widest text-primary animate-pulse">
                                    Regenerating...
                                  </span>
                                </div>
                              )}

                              <div className="absolute top-2 left-2 px-1.5 py-0.5 rounded bg-black/60 backdrop-blur text-[10px] font-mono text-white/80">
                                #{String(idx + 1).padStart(3, "0")}
                              </div>

                              {status !== "pending" && (
                                <div
                                  className={`absolute top-2 right-2 px-1.5 py-0.5 rounded backdrop-blur text-[10px] font-mono font-bold uppercase ${
                                    status === "approved"
                                      ? "bg-emerald-500/20 text-emerald-400 border border-emerald-500/30"
                                      : status === "rejected"
                                      ? "bg-red-500/20 text-red-400 border border-red-500/30"
                                      : "bg-primary/20 text-primary border border-primary/30"
                                  }`}
                                >
                                  {status}
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    ) : (
                      <div className="py-10 text-center">
                        <ImageIcon className="w-8 h-8 text-muted-foreground mx-auto mb-3" />
                        <p className="text-sm text-muted-foreground">
                          No frames found in storage for this script.
                        </p>
                      </div>
                    )}
                  </div>
                )}

                {activeTab === "audio" && (
                  <div className="glass-panel border border-white/5 rounded-2xl p-6">
                    <div className="flex items-center gap-2 mb-4">
                      <FileAudio className="w-5 h-5 text-primary" />
                      <h2 className="text-lg font-bold text-foreground">Audio Master &amp; Transcript</h2>
                    </div>
                    {isLoadingAssets ? (
                      <div className="flex items-center gap-2 text-xs font-mono uppercase tracking-widest text-muted-foreground py-6">
                        <Loader2 className="animate-spin w-4 h-4" />
                        Loading assets row...
                      </div>
                    ) : currentChunks.length === 0 ? (
                      <div className="py-10 text-center">
                        <FileAudio className="w-8 h-8 text-muted-foreground mx-auto mb-3" />
                        <p className="text-sm text-muted-foreground">
                          Assets are currently generating or missing from the matrix.
                        </p>
                      </div>
                    ) : (
                      <div className="flex flex-col gap-4">
                        {alignmentPayload && (
                          <div className="rounded-xl border border-cyan-500/20 bg-cyan-500/[0.04] p-4">
                            <div className="mb-3 flex items-center gap-2">
                              <Scissors className="h-4 w-4 text-cyan-400" />
                              <h3 className="text-sm font-bold text-foreground">
                                Audio alignment
                              </h3>
                              <span className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                                {formatClock(alignmentPayload.full_audio_duration_seconds)} master
                              </span>
                            </div>
                            {alignmentPayload.shorts_cuts.length === 0 &&
                            alignmentPayload.overlay_triggers.length === 0 ? (
                              <p className="text-xs text-muted-foreground">
                                Alignment row present, but no Shorts windows or overlay triggers yet.
                              </p>
                            ) : (
                              <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                                <div>
                                  <div className="mb-1.5 flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                                    <Scissors className="h-3 w-3" /> Shorts cuts
                                  </div>
                                  {alignmentPayload.shorts_cuts.length === 0 ? (
                                    <p className="text-xs text-muted-foreground">None detected.</p>
                                  ) : (
                                    <ul className="space-y-1">
                                      {alignmentPayload.shorts_cuts.map((cut, i) => (
                                        <li
                                          key={`${cut.start_time}-${cut.end_time}-${i}`}
                                          className="font-mono text-xs text-cyan-200"
                                        >
                                          {formatClock(cut.start_time)} → {formatClock(cut.end_time)}
                                        </li>
                                      ))}
                                    </ul>
                                  )}
                                </div>
                                <div>
                                  <div className="mb-1.5 flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                                    <Clock className="h-3 w-3" /> Overlay triggers
                                  </div>
                                  {alignmentPayload.overlay_triggers.length === 0 ? (
                                    <p className="text-xs text-muted-foreground">None detected.</p>
                                  ) : (
                                    <ul className="space-y-1">
                                      {alignmentPayload.overlay_triggers.slice(0, 12).map((trig, i) => (
                                        <li
                                          key={`${trig.word}-${trig.trigger_time}-${i}`}
                                          className="font-mono text-xs text-foreground"
                                        >
                                          <span className="text-primary">{trig.word}</span>
                                          <span className="text-muted-foreground"> @ {formatClock(trig.trigger_time)}</span>
                                        </li>
                                      ))}
                                    </ul>
                                  )}
                                </div>
                              </div>
                            )}
                            {alignmentPayload.warnings && alignmentPayload.warnings.length > 0 && (
                              <p className="mt-3 text-[11px] text-amber-400/90">
                                {alignmentPayload.warnings[0]}
                              </p>
                            )}
                          </div>
                        )}
                        {currentChunks.map((chunk, index) => {
                          const audioUrl = currentAudioUrls[index] || null;
                          return (
                            <div
                              key={index}
                              className="grid grid-cols-1 md:grid-cols-[300px_1fr] gap-4 p-4 rounded-xl bg-white/[0.02] border border-white/5"
                            >
                              {/* Left: Sticky audio player + status */}
                              <div className="md:sticky md:top-24 md:self-start flex flex-col gap-2">
                                <InlineAudioPlayer
                                  key={`${activeScriptId}-${activeLang}-${index}`}
                                  src={audioUrl}
                                  label={`Chunk ${index + 1} · ${activeAsset.language}`}
                                />
                                {audioUrl ? (
                                  <div className="flex items-center gap-1.5">
                                    <span className="inline-block w-1.5 h-1.5 rounded-full bg-emerald-400" />
                                    <span className="text-[10px] font-mono uppercase tracking-widest text-muted-foreground">
                                      Ready · part {index + 1}
                                    </span>
                                  </div>
                                ) : (
                                  <div className="flex items-center gap-1.5">
                                    <span className="inline-block w-1.5 h-1.5 rounded-full bg-amber-400 animate-pulse" />
                                    <span className="text-[10px] font-mono uppercase tracking-widest text-amber-400/80">
                                      Awaiting TTS render
                                    </span>
                                  </div>
                                )}
                              </div>

                              {/* Right: Script text with copy action */}
                              <div className="relative border-l border-white/5 pl-5">
                                <button
                                  onClick={() => {
                                    navigator.clipboard.writeText(chunk);
                                    toast({ title: `Chunk ${index + 1} copied to clipboard.` });
                                  }}
                                  className="absolute top-0 right-0 p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-white/5 transition"
                                  title="Copy chunk text"
                                  aria-label="Copy chunk text"
                                >
                                  <Copy className="w-3.5 h-3.5" />
                                </button>
                                <p className="text-base leading-relaxed text-foreground pr-8">
                                  <span className="text-primary font-mono mr-2">
                                    {String(index + 1).padStart(2, "0")}
                                  </span>
                                  <ScriptWithMarkers text={chunk} />
                                </p>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    )}

                  </div>
                )}
              </div>
            ) : (
              <div className="glass-panel border border-white/5 rounded-2xl p-10 text-center">
                <ShieldAlert className="w-8 h-8 text-muted-foreground mx-auto mb-3" />
                <h3 className="text-lg font-bold text-foreground mb-2">No Locale Selected</h3>
                <p className="text-sm text-muted-foreground">
                  Select a language from the sidebar to inspect assets.
                </p>
              </div>
            )}
          </section>
        </div>
    </TerminalShell>
  );
};

export default ProductionStudio;
