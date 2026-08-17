import {
  lazy,
  Suspense,
  memo,
  useState,
  useEffect,
  useCallback,
  useMemo,
  type Dispatch,
  type SetStateAction,
} from "react";
import {
  Sparkles,
  HelpCircle,
  Bot,
  Loader2,
  Wand2,
  Radar,
  Languages,
  Palette,
  Lock,
  Brain,
  History,
} from "lucide-react";
import { useLanguage } from "@/contexts/LanguageContext";
import { useToast } from "@/hooks/use-toast";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { supabaseProduction as supabase } from "@/integrations/supabase/production-client";

import {
  FIELD_CLASS,
  LANGUAGE_ENTRIES,
  MOCK_USER_ID,
  OPTION_CLASS,
  OUTPUT_LANGUAGE_TO_CODE,
  findPreset,
  type MockPreset,
  type PromptTemplateSeries,
} from "@/components/config-panel/constants";
import PresetModule from "@/components/config-panel/PresetModule";
import SeriesArchitecture from "@/components/config-panel/SeriesArchitecture";
import IntroStrategyStudio from "@/components/config-panel/IntroStrategyStudio";
import SponsorModule from "@/components/config-panel/SponsorModule";
import { API_BASE_URL } from "@/config/api";
import { globalTonesAsPresets } from "@/constants/toneProfiles";
import {
  type IntroStrategy,
  type OutroAndCta,
  type SponsorBlock,
} from "@/lib/generationPayload";

const ToneForgeModal = lazy(() => import("@/components/config-panel/ToneForgeModal"));

/* ─── Series Genome (mirrors pythons/series_creator.py GENOME_DEFAULTS) ─── */

export type SeriesGenome = {
  pacing?: "fast" | "methodical" | "cinematic";
  authority?: "high" | "peer" | "mentor";
  narrative?: "analytical" | "explanatory" | "documentary" | "collision";
  visual_density?: "high" | "medium" | "low";
  osint_time_horizon?: "48h" | "7d" | "30d" | "all_time";
  emotional_curve?: "tension_release" | "slow_burn" | "shock_audit";
  night_owl_scope?: "none" | "weekly" | "month";
  use_audience_memory?: boolean;
  audit_past_predictions?: boolean;
};

type SeriesRowWithGenome = PromptTemplateSeries & {
  series_genome?: SeriesGenome | null;
};

interface ConfigPanelProps {
  topic: string;
  setTopic: Dispatch<SetStateAction<string>>;
  language: string;
  setLanguage: Dispatch<SetStateAction<string>>;
  scriptLength: string;
  setScriptLength: Dispatch<SetStateAction<string>>;
  introStrategy: IntroStrategy;
  setIntroStrategy: Dispatch<SetStateAction<IntroStrategy>>;
  sponsor: string;
  setSponsor: Dispatch<SetStateAction<string>>;
  sponsorBlock: SponsorBlock;
  setSponsorBlock: Dispatch<SetStateAction<SponsorBlock>>;
  outroAndCta: OutroAndCta;
  setOutroAndCta: Dispatch<SetStateAction<OutroAndCta>>;
  styleSample: string;
  setStyleSample: Dispatch<SetStateAction<string>>;
  targetLanguages: string[];
  setTargetLanguages: Dispatch<SetStateAction<string[]>>;
  osintDepth: string;
  setOsintDepth: Dispatch<SetStateAction<string>>;
  disabled: boolean;
  setDisableSponsorResearch: (val: boolean) => void;
  seriesName?: string;
  setSeriesName?: Dispatch<SetStateAction<string>>;
  /** Audience Memory: open loops / promises from the last episode → Make.com payload. */
  audienceMemory?: string;
  setAudienceMemory?: Dispatch<SetStateAction<string>>;
}

/* ─── Field help tooltip (stable, memoized) ─── */

const FieldHint = memo(function FieldHint({ label, children }: { label: string; children: string }) {
  return (
    <TooltipProvider delayDuration={150}>
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            type="button"
            className="text-muted-foreground hover:text-primary transition-colors"
            aria-label={label}
          >
            <HelpCircle className="w-3.5 h-3.5" aria-hidden="true" />
          </button>
        </TooltipTrigger>
        <TooltipContent
          side="top"
          className="max-w-xs bg-black/90 border border-primary/30 text-xs text-foreground/90 leading-relaxed"
        >
          {children}
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
});

/* ─── Target language chips (isolated from brief keystrokes) ─── */

type TargetLanguagesProps = {
  targetLanguages: string[];
  excludedTargetCode: string | undefined;
  disabled: boolean;
  label: string;
  tooltip: string;
  onToggle: (code: string) => void;
};

const TargetLanguagesSection = memo(function TargetLanguagesSection({
  targetLanguages,
  excludedTargetCode,
  disabled,
  label,
  tooltip,
  onToggle,
}: TargetLanguagesProps) {
  return (
    <section className="space-y-2 relative z-10 pt-1" aria-labelledby="target-languages-label">
      <div className="flex items-center gap-1.5 text-[11px] font-semibold text-muted-foreground uppercase tracking-widest">
        <Languages className="w-3.5 h-3.5" aria-hidden="true" />
        <span id="target-languages-label">{label}</span>
        <FieldHint label="Target languages help">{tooltip}</FieldHint>
        {targetLanguages.length > 0 && (
          <span className="ml-auto text-[10px] font-mono text-primary/80 normal-case tracking-normal" aria-live="polite">
            {targetLanguages.length}/2
          </span>
        )}
      </div>
      <div className="flex flex-wrap gap-1.5" role="group" aria-label={label}>
        {LANGUAGE_ENTRIES.map(([name, code]) => {
          const isSelected = targetLanguages.includes(code);
          const isExcluded = code === excludedTargetCode;
          const atLimit = targetLanguages.length >= 2 && !isSelected;
          const chipDisabled = disabled || isExcluded || atLimit;

          return (
            <button
              key={code}
              type="button"
              onClick={() => onToggle(code)}
              disabled={chipDisabled}
              aria-pressed={isSelected}
              aria-label={`${name} (${code})${isExcluded ? " — main language, excluded" : ""}`}
              title={isExcluded ? "Main language — excluded from targets" : undefined}
              className={`
                px-2.5 py-1 rounded-md text-xs font-medium tracking-wide transition-colors border font-mono
                ${isSelected
                  ? "bg-primary/15 border-primary text-primary"
                  : "bg-black/30 border-white/10 text-muted-foreground hover:border-white/25 hover:text-foreground"
                }
                ${isExcluded ? "opacity-40 cursor-not-allowed line-through" : ""}
                ${atLimit ? "opacity-40 cursor-not-allowed" : ""}
                ${disabled ? "opacity-50 cursor-not-allowed" : ""}
              `}
            >
              {code}
              <span className="ml-1.5 opacity-60 font-sans font-normal">{name}</span>
            </button>
          );
        })}
      </div>
    </section>
  );
});

/* ─── Audience Memory (open loops from the last episode) ─── */

type AudienceMemoryProps = {
  audienceMemory: string;
  disabled: boolean;
  memoryEnabled: boolean;
  isLoading: boolean;
  onChange: (value: string) => void;
  onLoadFromLore: () => void;
};

const AudienceMemorySection = memo(function AudienceMemorySection({
  audienceMemory,
  disabled,
  memoryEnabled,
  isLoading,
  onChange,
  onLoadFromLore,
}: AudienceMemoryProps) {
  return (
    <section
      className={`space-y-2 relative z-10 pt-1 ${memoryEnabled ? "" : "opacity-50"}`}
      aria-labelledby="audience-memory-label"
    >
      <div className="flex items-center gap-1.5 text-[11px] font-semibold text-muted-foreground uppercase tracking-widest">
        <Brain className="w-3.5 h-3.5" aria-hidden="true" />
        <span id="audience-memory-label">Audience Memory — Open Loops</span>
        <FieldHint label="Audience Memory help">
          Promises made to viewers in the last episode (e.g. "next week we break down M2 supply").
          The Architect weaves their fulfillment into this script. Load from the Series Lore
          database or type manually. Disabled genomes (evergreen series) skip this entirely.
        </FieldHint>
        <button
          type="button"
          onClick={onLoadFromLore}
          disabled={disabled || !memoryEnabled || isLoading}
          aria-label="Load open loops from last episode"
          className="ml-auto px-2.5 py-1 rounded-md text-[11px] font-semibold border border-primary/40 text-primary hover:bg-primary/10 transition-colors disabled:opacity-40 disabled:cursor-not-allowed flex items-center gap-1.5"
        >
          {isLoading ? (
            <Loader2 className="w-3 h-3 animate-spin" aria-hidden="true" />
          ) : (
            <History className="w-3 h-3" aria-hidden="true" />
          )}
          Load last episode
        </button>
      </div>
      <textarea
        value={audienceMemory}
        onChange={(e) => onChange(e.target.value)}
        disabled={disabled || !memoryEnabled}
        rows={3}
        placeholder={
          memoryEnabled
            ? 'e.g. LAST EPISODE PROMISED: "We\'ll dissect M2 supply vs BTC next week" — must be fulfilled in this script.'
            : "This series genome has Audience Memory disabled (standalone/evergreen format)."
        }
        aria-label="Audience Memory open loops"
        className={`${FIELD_CLASS} resize-none`}
      />
    </section>
  );
});

/* ─── Settings grid (stable unless its own props change) ─── */

/** Video Length → locked OSINT source count (Don't make me think). */
const SCRIPT_LENGTH_TO_OSINT: Record<string, string> = {
  short: "6",
  standard: "15",
  long: "30",
};

type SettingsGridProps = {
  language: string;
  setLanguage: Dispatch<SetStateAction<string>>;
  scriptLength: string;
  setScriptLength: Dispatch<SetStateAction<string>>;
  osintDepth: string;
  disabled: boolean;
  seriesName: string;
  availableSeries: PromptTemplateSeries[];
  isSeriesListLoading: boolean;
  onSeriesChange: (value: string) => void;
  onOpenSeriesCreator: () => void;
  labels: {
    mainLanguage: string;
    videoLength: string;
    seriesArchitectureBinding: string;
    langPl: string;
    langDe: string;
    langEs: string;
    langAr: string;
    langTr: string;
    langJa: string;
    langKo: string;
    lenShort: string;
    lenStandard: string;
    lenLong: string;
  };
};

const SettingsGrid = memo(function SettingsGrid({
  language,
  setLanguage,
  scriptLength,
  setScriptLength,
  osintDepth,
  disabled,
  seriesName,
  availableSeries,
  isSeriesListLoading,
  onSeriesChange,
  onOpenSeriesCreator,
  labels,
}: SettingsGridProps) {
  return (
    <div className="grid grid-cols-1 md:grid-cols-2 gap-4 relative z-10 pt-2">
      <SeriesArchitecture
        seriesName={seriesName}
        availableSeries={availableSeries}
        isLoading={isSeriesListLoading}
        disabled={disabled}
        titleLabel={labels.seriesArchitectureBinding}
        newSeriesLabel="Create new series architecture"
        onSeriesChange={onSeriesChange}
        onOpenCreator={onOpenSeriesCreator}
      />

      <div className="space-y-1.5">
        <label htmlFor="main-language" className="text-[11px] font-semibold text-muted-foreground uppercase tracking-widest">
          {labels.mainLanguage}
        </label>
        <select
          id="main-language"
          value={language}
          onChange={(e) => setLanguage(e.target.value)}
          disabled={disabled}
          aria-label={labels.mainLanguage}
          className={FIELD_CLASS}
        >
          <option className={OPTION_CLASS} value="English">English EN</option>
          <option className={OPTION_CLASS} value="Polish">{labels.langPl} PL</option>
          <option className={OPTION_CLASS} value="German">{labels.langDe} DE</option>
          <option className={OPTION_CLASS} value="Spanish">{labels.langEs} ES</option>
          <option className={OPTION_CLASS} value="Arabic">{labels.langAr} AR</option>
          <option className={OPTION_CLASS} value="Turkish">{labels.langTr} TR</option>
          <option className={OPTION_CLASS} value="Japanese">{labels.langJa} JA</option>
          <option className={OPTION_CLASS} value="Korean">{labels.langKo} KO</option>
        </select>
      </div>

      <div className="space-y-1.5">
        <label htmlFor="video-length" className="text-[11px] font-semibold text-muted-foreground uppercase tracking-widest">
          {labels.videoLength}
        </label>
        <select
          id="video-length"
          value={scriptLength}
          onChange={(e) => setScriptLength(e.target.value)}
          disabled={disabled}
          aria-label={labels.videoLength}
          className={FIELD_CLASS}
        >
          <option className={OPTION_CLASS} value="short">{labels.lenShort}</option>
          <option className={OPTION_CLASS} value="standard">{labels.lenStandard}</option>
          <option className={OPTION_CLASS} value="long">{labels.lenLong}</option>
        </select>
      </div>

      <div className="space-y-1.5">
        <div className="flex items-center gap-1.5 text-[11px] font-semibold text-muted-foreground uppercase tracking-widest">
          <Radar className="w-3.5 h-3.5 opacity-70" aria-hidden="true" />
          <label htmlFor="osint-depth" className="flex items-center gap-1.5">
            Live News &amp; Market Intelligence
            <Lock className="w-3 h-3 text-muted-foreground/80" aria-hidden="true" />
            <span className="sr-only">Locked — calibrated to video length</span>
          </label>
          <FieldHint label="Live News & Market Intelligence help">
            The number of sources per episode. This limit is dynamically locked based on the selected Video Length.
          </FieldHint>
        </div>
        <select
          id="osint-depth"
          value={osintDepth}
          disabled
          aria-label="Live News and Market Intelligence depth (locked to video length)"
          aria-disabled="true"
          className={`${FIELD_CLASS} opacity-50 cursor-not-allowed bg-white/5 text-muted-foreground`}
        >
          <option className={OPTION_CLASS} value="6">Standard (6 sources)</option>
          <option className={OPTION_CLASS} value="15">Deep Dive (15 sources — Premium)</option>
          <option className={OPTION_CLASS} value="30">Investigative (30 sources — God Mode)</option>
        </select>
      </div>

    </div>
  );
});

/* ─── Main panel ─── */

const ConfigPanel = ({
  topic,
  setTopic,
  language,
  setLanguage,
  scriptLength,
  setScriptLength,
  introStrategy,
  setIntroStrategy,
  sponsor,
  setSponsor,
  sponsorBlock,
  setSponsorBlock,
  outroAndCta,
  setOutroAndCta,
  styleSample,
  setStyleSample,
  targetLanguages,
  setTargetLanguages,
  osintDepth,
  setOsintDepth,
  disabled,
  setDisableSponsorResearch,
  seriesName = "",
  setSeriesName,
  audienceMemory = "",
  setAudienceMemory,
  fedContext = "",
  setFedContext,
}: ConfigPanelProps) => {
  const { toast } = useToast();
  const { t } = useLanguage();

  const [assistantOpen, setAssistantOpen] = useState(false);
  const [assistantInput, setAssistantInput] = useState("");
  const [isAssistantLoading, setIsAssistantLoading] = useState(false);
  const [assistantError, setAssistantError] = useState("");

  const [seriesCreatorOpen, setSeriesCreatorOpen] = useState(false);
  const [newSeriesName, setNewSeriesName] = useState("");
  const [newSeriesDesc, setNewSeriesDesc] = useState("");
  const [isSeriesLoading, setIsSeriesLoading] = useState(false);

  const [availableSeries, setAvailableSeries] = useState<SeriesRowWithGenome[]>([]);
  const [isSeriesListLoading, setIsSeriesListLoading] = useState(true);
  const [isMemoryLoading, setIsMemoryLoading] = useState(false);

  const [selectedStylePresetId, setSelectedStylePresetId] = useState("");

  // Globals first; custom Tone Forge profiles append after.
  const [customStylePresets, setCustomStylePresets] = useState<MockPreset[]>([]);
  const stylePresets = useMemo(
    () => [...globalTonesAsPresets(), ...customStylePresets],
    [customStylePresets]
  );

  const [toneForgeOpen, setToneForgeOpen] = useState(false);
  const [isExtractingSponsor, setIsExtractingSponsor] = useState(false);

  const fetchAvailableSeries = useCallback(async () => {
    setIsSeriesListLoading(true);
    try {
      const { data, error } = await supabase
        .from("prompt_templates" as any)
        .select("series_type, user_id, series_genome")
        .in("user_id", ["global", MOCK_USER_ID])
        .order("series_type");

      if (error) throw error;
      setAvailableSeries((data as SeriesRowWithGenome[]) ?? []);
    } catch (error) {
      console.error("Failed to load prompt_templates:", error);
      setAvailableSeries([]);
    } finally {
      setIsSeriesListLoading(false);
    }
  }, []);

  const excludedTargetCode = OUTPUT_LANGUAGE_TO_CODE[language];
  const styleLocked = styleSample.trim().length > 0;

  // Genome of the currently bound series — drives context-aware UI.
  const selectedGenome = useMemo<SeriesGenome | null>(() => {
    const row = availableSeries.find((s) => s.series_type === seriesName);
    return row?.series_genome ?? null;
  }, [availableSeries, seriesName]);

  // No genome (legacy series) → assume memory is on; explicit false → off.
  const memoryEnabled = selectedGenome?.use_audience_memory !== false;
  const showFedContext =
    selectedGenome?.audit_past_predictions === true ||
    selectedGenome?.narrative === "collision";

  // Pull unfulfilled loops + last thesis from series_lore via the
  // get_audience_memory RPC (see Database/sentient_engine_migration.sql).
  const handleLoadMemory = useCallback(async () => {
    if (!seriesName || isMemoryLoading) return;
    setIsMemoryLoading(true);
    try {
      const { data, error } = await (supabase as any).rpc("get_audience_memory", {
        p_series_name: seriesName,
      });
      if (error) throw error;

      const lore = (data ?? {}) as {
        last_episode_number?: number | null;
        last_core_thesis?: string | null;
        last_predictions?: string | null;
        unfulfilled_loops?: Array<{
          loop_id?: string;
          topic?: string;
          promised_phrase?: string;
        }>;
      };

      const loops = lore.unfulfilled_loops ?? [];
      const blocks = [
        lore.last_core_thesis ? `LAST EPISODE THESIS: ${lore.last_core_thesis}` : "",
        lore.last_predictions ? `LAST PREDICTIONS ON RECORD: ${lore.last_predictions}` : "",
        loops.length
          ? `OPEN LOOPS TO FULFILL THIS EPISODE:\n${loops
              .map(
                (l) =>
                  `- [${l.loop_id ?? "loop"}] ${l.topic ?? "unknown topic"}: "${l.promised_phrase ?? ""}"`
              )
              .join("\n")}`
          : "OPEN LOOPS: none recorded — do not fabricate callbacks.",
      ].filter(Boolean);

      setAudienceMemory?.(blocks.join("\n\n"));
      toast({
        title: "Audience Memory loaded",
        description: loops.length
          ? `${loops.length} open loop(s) pulled from Series Lore.`
          : "No open loops on record for this series.",
      });
    } catch (error) {
      console.error("Audience Memory load failed:", error);
      toast({
        variant: "destructive",
        title: "Memory load failed",
        description: "Could not reach series_lore. Type the open loops manually.",
      });
    } finally {
      setIsMemoryLoading(false);
    }
  }, [seriesName, isMemoryLoading, setAudienceMemory, toast]);

  const handleMemoryChange = useCallback(
    (value: string) => setAudienceMemory?.(value),
    [setAudienceMemory]
  );
  const handleFedContextChange = useCallback(
    (value: string) => setFedContext?.(value),
    [setFedContext]
  );

  const selectedStylePreset = useMemo(
    () => findPreset(stylePresets, selectedStylePresetId),
    [stylePresets, selectedStylePresetId]
  );

  const settingsLabels = useMemo(
    () => ({
      mainLanguage: t.mainLanguageLabel || "Main Language",
      videoLength: t.videoLengthLabel || "Video Length",
      seriesArchitectureBinding: t.seriesArchitectureBinding || "SERIES ARCHITECTURE BINDING",
      langPl: t.langPl || "Polish",
      langDe: t.langDe || "German",
      langEs: t.langEs || "Spanish",
      langAr: t.langAr || "Arabic",
      langTr: t.langTr || "Turkish",
      langJa: t.langJa || "Japanese",
      langKo: t.langKo || "Korean",
      lenShort: t.lenShort || "Short (10 min)",
      lenStandard: t.lenStandard || "Standard (20 min)",
      lenLong: t.lenLong || "Long (30 min)",
    }),
    [t]
  );

  useEffect(() => {
    fetchAvailableSeries();
  }, [fetchAvailableSeries]);

  // Lock OSINT Depth to Video Length (short→6, standard→15, long→30)
  useEffect(() => {
    const mapped = SCRIPT_LENGTH_TO_OSINT[scriptLength] ?? "15";
    setOsintDepth(mapped);
  }, [scriptLength, setOsintDepth]);

  useEffect(() => {
    if (isSeriesListLoading || availableSeries.length === 0 || !setSeriesName) return;
    const isCurrentValid = availableSeries.some((s) => s.series_type === seriesName);
    if (!seriesName || !isCurrentValid) {
      setSeriesName(availableSeries[0].series_type);
    }
  }, [isSeriesListLoading, availableSeries, seriesName, setSeriesName]);

  useEffect(() => {
    if (!sponsorBlock.enabled) {
      setDisableSponsorResearch(false);
      return;
    }
    setDisableSponsorResearch(sponsor.trim().length > 100);
  }, [sponsor, sponsorBlock.enabled, setDisableSponsorResearch]);

  useEffect(() => {
    if (!excludedTargetCode) return;
    setTargetLanguages((prev) =>
      prev.includes(excludedTargetCode) ? prev.filter((c) => c !== excludedTargetCode) : prev
    );
  }, [excludedTargetCode, setTargetLanguages]);

  const toggleTargetLanguage = useCallback(
    (code: string) => {
      if (disabled || code === excludedTargetCode) return;
      setTargetLanguages((prev) => {
        if (prev.includes(code)) return prev.filter((c) => c !== code);
        if (prev.length >= 2) return prev;
        return [...prev, code];
      });
    },
    [disabled, excludedTargetCode, setTargetLanguages]
  );

  const handleAutoExtract = useCallback(async () => {
    if (isExtractingSponsor) return;

    setIsExtractingSponsor(true);
    try {
      // Mock / timeout until the FastAPI sponsor parser is deployed.
      await new Promise((resolve) => setTimeout(resolve, 2000));

      setSponsorBlock((prev) => ({
        ...prev,
        enabled: true,
        brand_name: "Supabase",
        product_name: "Vector Database",
        must_say: [
          "Open-source alternative to Firebase",
          "Scale to millions of requests",
        ],
        forbidden_claims: [
          "Guaranteed 0 latency",
          "Will instantly fix bad code",
        ],
        script_flexibility: "guided",
        offer: {
          ...prev.offer,
          code: "AUDIT20",
          discount_detail: "20% off for 3 months",
        },
      }));

      toast({
        title: "Rules extracted",
        description: "Sponsor Studio fields were filled from the brief (mock parser).",
      });
    } finally {
      setIsExtractingSponsor(false);
    }
  }, [isExtractingSponsor, setSponsorBlock, toast]);

  const applyPreset = useCallback(
    (
      presetId: string,
      presets: MockPreset[],
      setSelectedId: Dispatch<SetStateAction<string>>,
      setValue?: Dispatch<SetStateAction<string>>
    ) => {
      setSelectedId(presetId);
      const preset = findPreset(presets, presetId);
      setValue?.(preset?.content ?? "");
    },
    []
  );

  const handleSelectStyle = useCallback(
    (id: string) => applyPreset(id, stylePresets, setSelectedStylePresetId, setStyleSample),
    [applyPreset, stylePresets, setStyleSample]
  );

  // Tone Forge save: full JSON → customStylePresets (after globals) + styleSample.
  const handleToneProfileSaved = useCallback(
    (directiveContent: string, presetName: string) => {
      const newPreset: MockPreset = {
        id: `style-${Date.now()}`,
        name: presetName,
        content: directiveContent,
      };
      setCustomStylePresets((prev) => [...prev, newPreset]);
      setSelectedStylePresetId(newPreset.id);
      setStyleSample(directiveContent);
      toast({
        title: "Tone Profile saved!",
        description: `"${presetName}" is now the active Style Sample.`,
      });
    },
    [setStyleSample, toast]
  );

  const openToneForge = useCallback(() => setToneForgeOpen(true), []);
  const closeToneForge = useCallback(() => setToneForgeOpen(false), []);

  const handleSeriesChange = useCallback(
    (value: string) => {
      setSeriesName?.(value);
    },
    [setSeriesName]
  );

  const openSeriesCreator = useCallback(() => setSeriesCreatorOpen(true), []);
  const closeSeriesCreator = useCallback(() => setSeriesCreatorOpen(false), []);
  const openAssistant = useCallback(() => setAssistantOpen(true), []);
  const closeAssistant = useCallback(() => setAssistantOpen(false), []);

  const handleFormatBrief = useCallback(async () => {
    setAssistantError("");
    setIsAssistantLoading(true);

    try {
      const response = await fetch("/api/format-brief", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt: assistantInput }),
      });

      if (!response.ok) throw new Error("API Request Failed");

      const data = await response.json();

      if (data.formattedText) {
        setTopic(data.formattedText);
        setAssistantOpen(false);
        setAssistantInput("");
        toast({
          title: t.briefSuccessTitle || "Brief optimized!",
          description: t.briefSuccessDesc || "AI structured your notes.",
        });
      } else if (data.is_actionable !== undefined) {
        const formatted = `CORE THESIS:\n${data.core_thesis}\n\nPROPRIETARY ALPHA & STRATEGY:\n${data.alpha ? data.alpha : "None provided."}\n\nMANDATORY RESEARCH VECTORS:\n${data.research_vectors?.join(", ")}`;
        setTopic(formatted);
        setAssistantOpen(false);
        setAssistantInput("");
      } else {
        setAssistantError(
          t.briefContextError ||
            "Not enough context! Describe the market situation so the model has something to analyze."
        );
      }
    } catch {
      setAssistantError(
        t.briefApiError || "Failed to connect to the Assistant. Try again or type the brief manually."
      );
    } finally {
      setIsAssistantLoading(false);
    }
  }, [assistantInput, setTopic, t, toast]);

  const handleCreateSeries = useCallback(async () => {
    setIsSeriesLoading(true);
    const controller = new AbortController();
    const timeoutId = window.setTimeout(() => controller.abort(), 100_000);

    try {
      const payload = {
        user_id: MOCK_USER_ID,
        series_name: newSeriesName,
        // Narrative Blueprint ignores length; keep "standard" for API backward-compat
        duration_minutes: 20,
        user_description: newSeriesDesc,
        // Episode JSON (intro_strategy / sponsor_block / outro_and_cta) intentionally
        // omitted — those belong on the Make.com generation webhook, not series create.
      };

      const response = await fetch(`${API_BASE_URL}/create-series`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        signal: controller.signal,
      });

      if (!response.ok) {
        let detail = `HTTP ${response.status}`;
        try {
          const errBody = await response.json();
          if (errBody?.detail) {
            detail =
              typeof errBody.detail === "string"
                ? errBody.detail
                : JSON.stringify(errBody.detail);
          }
        } catch {
          /* non-JSON error body */
        }
        throw new Error(detail);
      }

      const data = await response.json();
      const createdSeriesType =
        data.generated_series_type || newSeriesName.toUpperCase().replace(/ /g, "_");

      setSeriesName?.(createdSeriesType);
      setSeriesCreatorOpen(false);
      setNewSeriesName("");
      setNewSeriesDesc("");
      await fetchAvailableSeries();

      toast({
        title: "Series Secured!",
        description: "New architectural pacing saved to Supabase.",
      });
    } catch (error) {
      console.error("Series create failed:", error);
      const isAbort =
        (error instanceof DOMException && error.name === "AbortError") ||
        (error instanceof Error && error.name === "AbortError");

      toast({
        variant: "destructive",
        title: isAbort ? "Request timed out" : "Series creation failed",
        description: isAbort
          ? "Request timed out. The server took too long to respond."
          : error instanceof Error
            ? error.message
            : "Failed to reach the FastAPI server.",
      });
    } finally {
      window.clearTimeout(timeoutId);
      setIsSeriesLoading(false);
    }
  }, [newSeriesName, newSeriesDesc, setSeriesName, fetchAvailableSeries, toast]);

  return (
    <article
      className="bg-slate-950/50 border border-white/10 p-5 space-y-4 relative rounded-lg shadow-xl"
      aria-labelledby="config-panel-title"
    >
      <header className="flex items-center gap-2 mb-0.5">
        <Sparkles className="w-4 h-4 text-primary" aria-hidden="true" />
        <h2 id="config-panel-title" className="text-base font-semibold text-foreground tracking-tight">
          {t.configuration || "Configuration"}
        </h2>
        <span className="ml-auto text-[10px] font-mono uppercase tracking-widest text-muted-foreground/70">
          Terminal
        </span>
      </header>

      {/* AI Brief Assistant */}
      {assistantOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-background/80 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="ai-brief-title"
        >
          <article className="bg-slate-950/95 border border-white/10 shadow-2xl rounded-lg p-6 w-full max-w-lg relative">
            <h3 id="ai-brief-title" className="text-base font-semibold text-foreground mb-2 flex items-center gap-2">
              <Bot className="w-4 h-4 text-primary" aria-hidden="true" />
              {t.aiBuilderTitle || "AI Brief Builder"}
            </h3>
            <p className="text-sm text-muted-foreground mb-4">
              {t.aiBuilderDesc ||
                "What's your market take today? Write your raw thoughts, we'll structure it perfectly for the OSINT engine."}
            </p>
            <label htmlFor="assistant-input" className="sr-only">
              {t.aiBuilderPlaceholder || "Raw market notes"}
            </label>
            <textarea
              id="assistant-input"
              className={`${FIELD_CLASS} resize-none mb-2`}
              rows={4}
              value={assistantInput}
              onChange={(e) => setAssistantInput(e.target.value)}
              placeholder={t.aiBuilderPlaceholder || "e.g. BTC is a trap, waiting for 40k due to the Fed meeting..."}
              aria-invalid={Boolean(assistantError)}
            />
            {assistantError && (
              <p className="text-xs text-destructive mb-4" role="alert">
                {assistantError}
              </p>
            )}
            <div className="flex justify-end gap-3 mt-4">
              <button
                type="button"
                onClick={closeAssistant}
                aria-label={t.cancel}
                className="px-3 py-2 text-sm font-medium text-muted-foreground hover:text-foreground"
              >
                {t.cancel}
              </button>
              <button
                type="button"
                onClick={handleFormatBrief}
                disabled={isAssistantLoading || !assistantInput.trim()}
                aria-label={t.formatBriefBtn || "Format Brief"}
                className="px-4 py-2 bg-primary text-primary-foreground rounded-md text-sm font-semibold hover:bg-primary/90 disabled:opacity-50 flex items-center gap-2"
              >
                {isAssistantLoading && <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />}
                {t.formatBriefBtn || "Format Brief"}
              </button>
            </div>
          </article>
        </div>
      )}

      {/* Series Creator */}
      {seriesCreatorOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-background/80 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="series-creator-title"
        >
          <article className="bg-slate-950/95 border border-white/10 shadow-2xl rounded-lg p-6 w-full max-w-lg relative">
            <h3 id="series-creator-title" className="text-base font-semibold text-foreground mb-2 flex items-center gap-2">
              <Wand2 className="w-4 h-4 text-primary" aria-hidden="true" />
              Create Custom Series
            </h3>
            <p className="text-sm text-muted-foreground mb-4">
              Define the rules and vibe for your new series. The AI will generate a scalable Narrative Blueprint and save it to the database.
            </p>

            <div className="space-y-4">
              <div>
                <label htmlFor="new-series-name" className="text-[11px] font-semibold text-muted-foreground uppercase tracking-widest mb-1 block">
                  Series Name
                </label>
                <input
                  id="new-series-name"
                  type="text"
                  value={newSeriesName}
                  onChange={(e) => setNewSeriesName(e.target.value)}
                  placeholder="e.g. MROCZNE KRYPTO"
                  aria-label="Series Name"
                  className={FIELD_CLASS}
                />
              </div>

              <div>
                <label htmlFor="new-series-desc" className="text-[11px] font-semibold text-muted-foreground uppercase tracking-widest mb-1 block">
                  Series Vibe & Description
                </label>
                <textarea
                  id="new-series-desc"
                  className={`${FIELD_CLASS} resize-none`}
                  rows={3}
                  value={newSeriesDesc}
                  onChange={(e) => setNewSeriesDesc(e.target.value)}
                  placeholder="e.g. Dark format, heavily critical of current market cycles. High FOMO generation..."
                  aria-label="Series Vibe & Description"
                />
              </div>
            </div>

            <div className="flex justify-end gap-3 mt-6">
              <button
                type="button"
                onClick={closeSeriesCreator}
                aria-label={t.cancel}
                className="px-3 py-2 text-sm font-medium text-muted-foreground hover:text-foreground"
              >
                {t.cancel}
              </button>
              <button
                type="button"
                onClick={handleCreateSeries}
                disabled={isSeriesLoading || !newSeriesName.trim() || !newSeriesDesc.trim()}
                aria-label={t.generateAndSave}
                className="px-4 py-2 bg-primary text-primary-foreground rounded-md text-sm font-semibold hover:bg-primary/90 disabled:opacity-50 flex items-center gap-2"
              >
                {isSeriesLoading && <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />}
                {t.generateAndSave}
              </button>
            </div>
          </article>
        </div>
      )}

      {/* Tone Forge — Style Sample DNA (YouTube / Describe / Raw JSON) */}
      {toneForgeOpen && (
        <Suspense
          fallback={
            <div
              className="fixed inset-0 z-50 flex items-center justify-center bg-background/60"
              role="status"
              aria-live="polite"
              aria-label="Loading Tone Forge"
            >
              <Loader2 className="w-6 h-6 animate-spin text-primary" aria-hidden="true" />
            </div>
          }
        >
          <ToneForgeModal
            cancelLabel={t.cancel}
            onClose={closeToneForge}
            onSave={handleToneProfileSaved}
          />
        </Suspense>
      )}

      {/* Brief */}
      <section className="space-y-2" aria-labelledby="main-topic-label">
        <div className="flex items-center gap-2 text-sm font-medium text-secondary-foreground flex-wrap">
          <Sparkles className="w-3.5 h-3.5 text-muted-foreground" aria-hidden="true" />
          <label id="main-topic-label" htmlFor="main-topic-brief">
            {t.mainTopic || "Main Topic / Brief"}
          </label>
          <FieldHint label="Brief help">
            {t.topicTooltip ||
              "PRO TIP: Write the brief in the language of your target region to fetch local Perplexity sources. Be extremely detailed."}
          </FieldHint>
          <button
            type="button"
            onClick={openAssistant}
            aria-label={t.briefBuilderBtn}
            className="ml-auto px-3 py-1.5 rounded-md text-xs font-semibold text-primary-foreground bg-primary hover:bg-primary/90 transition-colors"
          >
            {t.briefBuilderBtn}
          </button>
        </div>

        <textarea
          id="main-topic-brief"
          value={topic}
          onChange={(e) => setTopic(e.target.value)}
          disabled={disabled}
          placeholder={t.topicPlaceholder || "Enter your video topic..."}
          rows={5}
          aria-describedby="gigo-disclaimer"
          className={`${FIELD_CLASS} resize-none`}
        />
        <p id="gigo-disclaimer" className="text-[11px] text-muted-foreground/60 italic mt-1 leading-tight font-mono">
          {t.gigoDisclaimer ||
            "Note: AI research quality depends entirely on your input. Garbage In, Garbage Out. Review your brief before generating."}
        </p>
      </section>

      {/* Style Sample — kept right below the Brief so voice DNA is set before anything else */}
      <PresetModule
        icon={<Palette className="w-3.5 h-3.5" />}
        title={t.stylePresetLabel}
        selectLabel={t.selectFromSaved}
        generateLabel={t.generateNew}
        presets={stylePresets}
        selectedId={selectedStylePresetId}
        selectedPreset={selectedStylePreset}
        previewFallback={styleSample}
        disabled={disabled}
        onSelect={handleSelectStyle}
        onGenerateNew={openToneForge}
      />
      {styleLocked && !selectedStylePreset && (
        <textarea
          value={styleSample}
          readOnly
          rows={4}
          aria-label="Active Style Sample (Linguistic Cloning JSON)"
          className={`${FIELD_CLASS} resize-none opacity-80 cursor-default -mt-2`}
        />
      )}

      <TargetLanguagesSection
        targetLanguages={targetLanguages}
        excludedTargetCode={excludedTargetCode}
        disabled={disabled}
        label={t.targetLanguagesMax2}
        tooltip={t.targetLanguagesTooltip}
        onToggle={toggleTargetLanguage}
      />

      <SettingsGrid
        language={language}
        setLanguage={setLanguage}
        scriptLength={scriptLength}
        setScriptLength={setScriptLength}
        osintDepth={osintDepth}
        disabled={disabled}
        seriesName={seriesName}
        availableSeries={availableSeries}
        isSeriesListLoading={isSeriesListLoading}
        onSeriesChange={handleSeriesChange}
        onOpenSeriesCreator={openSeriesCreator}
        labels={settingsLabels}
      />

      {/* Sentient layer: what we owe the audience + the FOMC collision inputs */}
      <AudienceMemorySection
        audienceMemory={audienceMemory}
        disabled={disabled}
        memoryEnabled={memoryEnabled}
        isLoading={isMemoryLoading}
        onChange={handleMemoryChange}
        onLoadFromLore={handleLoadMemory}
      />

      {showFedContext && (
        <FedContextSection
          fedContext={fedContext}
          disabled={disabled}
          onChange={handleFedContextChange}
        />
      )}

      {/* Narrative Orchestration: Intro → Sponsor → Outro (outro lives inside Sponsor Studio) */}
      <IntroStrategyStudio
        introStrategy={introStrategy}
        disabled={disabled}
        onChange={setIntroStrategy}
      />

      <SponsorModule
        sponsorBrief={sponsor}
        sponsorBlock={sponsorBlock}
        outroAndCta={outroAndCta}
        disabled={disabled}
        isExtracting={isExtractingSponsor}
        onSponsorBriefChange={setSponsor}
        onSponsorBlockChange={setSponsorBlock}
        onOutroAndCtaChange={setOutroAndCta}
        onAutoExtract={handleAutoExtract}
      />
    </article>
  );
};

export default memo(ConfigPanel);
