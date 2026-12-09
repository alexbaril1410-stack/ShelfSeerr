import { useCallback, useMemo, useState } from 'react';

import { useMountEffect } from '../hooks/useMountEffect';
import {
  getScoringConfigurationV2,
  saveScoringConfigurationV2,
  simulateScoringV2,
} from '../services/api';
import type {
  ScoringCondition,
  ScoringConditionGroup,
  ScoringConfigurationV2,
  ScoringSimulationResponse,
} from '../services/api';

interface ScoringPageProps {
  onShowToast?: (message: string, type: 'success' | 'error' | 'info') => void;
}

type ConditionNode = ScoringCondition | ScoringConditionGroup;

const FIELDS = [
  ['title', 'Titre'],
  ['series', 'Série'],
  ['volume', 'Tome / volume'],
  ['multi_volume_bundle', 'Compilation de plusieurs tomes'],
  ['author', 'Auteur'],
  ['language', 'Langue'],
  ['format', 'Format'],
  ['indexer', 'Indexer'],
  ['bitrate', 'Débit audio (kbps)'],
  ['sample_rate', 'Fréquence audio (Hz)'],
  ['codec', 'Codec audio'],
  ['channels', 'Canaux audio'],
  ['duration', 'Durée'],
] as const;

const OPERATORS = [
  ['equals', 'Est égal à'],
  ['not_equals', 'Est différent de'],
  ['contains', 'Contient'],
  ['not_contains', 'Ne contient pas'],
  ['greater_than', 'Supérieur à'],
  ['greater_or_equal', 'Supérieur ou égal à'],
  ['less_than', 'Inférieur à'],
  ['less_or_equal', 'Inférieur ou égal à'],
  ['exists', 'Information disponible'],
  ['missing', 'Information absente'],
  ['regex', 'Expression régulière'],
] as const;

const isGroup = (node: ConditionNode): node is ScoringConditionGroup => 'conditions' in node;

const updateNodeAtPath = (
  root: ScoringConditionGroup,
  path: number[],
  updater: (node: ConditionNode) => ConditionNode,
): ScoringConditionGroup => {
  if (path.length === 0) {
    const updated = updater(root);
    return isGroup(updated) ? updated : root;
  }
  const [index, ...rest] = path;
  return {
    ...root,
    conditions: root.conditions.map((child, childIndex) => {
      if (childIndex !== index) return child;
      if (rest.length === 0) return updater(child);
      return isGroup(child) ? updateNodeAtPath(child, rest, updater) : child;
    }),
  };
};

const newCondition = (): ScoringCondition => ({
  field: 'title',
  operator: 'contains',
  value: '',
  negate: false,
  required: false,
});

const newGroup = (): ScoringConditionGroup => ({
  operator: 'all',
  conditions: [newCondition()],
});

function ConditionEditor({
  node,
  path,
  onUpdate,
  onRemove,
}: {
  node: ConditionNode;
  path: number[];
  onUpdate: (path: number[], updater: (node: ConditionNode) => ConditionNode) => void;
  onRemove?: (path: number[]) => void;
}) {
  if (isGroup(node)) {
    return (
      <div className="space-y-3 rounded-xl border border-(--border-muted) bg-(--bg) p-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-semibold tracking-wide text-(--text-muted) uppercase">
            Groupe de conditions
          </span>
          <select
            aria-label="Combinaison des conditions"
            value={node.operator}
            onChange={(event) =>
              onUpdate(path, (current) =>
                isGroup(current)
                  ? { ...current, operator: event.target.value === 'any' ? 'any' : 'all' }
                  : current,
              )
            }
            className="rounded-lg border border-(--border-muted) bg-(--bg-soft) px-3 py-2 text-sm"
          >
            <option value="all">Toutes les conditions (ET)</option>
            <option value="any">Au moins une condition (OU)</option>
          </select>
          {onRemove && (
            <button
              type="button"
              onClick={() => onRemove(path)}
              className="ml-auto text-xs text-red-400 hover:text-red-300"
            >
              Supprimer le groupe
            </button>
          )}
        </div>
        <div className="space-y-2 border-l-2 border-(--border-muted) pl-3">
          {node.conditions.map((child, index) => (
            <ConditionEditor
              key={path.concat(index).join('-')}
              node={child}
              path={path.concat(index)}
              onUpdate={onUpdate}
              onRemove={
                node.conditions.length > 1
                  ? (childPath) =>
                      onUpdate(childPath.slice(0, -1), (parent) =>
                        isGroup(parent)
                          ? {
                              ...parent,
                              conditions: parent.conditions.filter(
                                (_, i) => i !== childPath[childPath.length - 1],
                              ),
                            }
                          : parent,
                      )
                  : undefined
              }
            />
          ))}
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() =>
              onUpdate(path, (current) =>
                isGroup(current)
                  ? { ...current, conditions: [...current.conditions, newCondition()] }
                  : current,
              )
            }
            className="rounded-lg border border-(--border-muted) px-3 py-1.5 text-xs hover:bg-(--bg-soft)"
          >
            + Ajouter une condition
          </button>
          <button
            type="button"
            onClick={() =>
              onUpdate(path, (current) =>
                isGroup(current)
                  ? { ...current, conditions: [...current.conditions, newGroup()] }
                  : current,
              )
            }
            className="rounded-lg border border-(--border-muted) px-3 py-1.5 text-xs hover:bg-(--bg-soft)"
          >
            + Ajouter un sous-groupe
          </button>
        </div>
      </div>
    );
  }

  const needsValue = !['exists', 'missing'].includes(node.operator);
  return (
    <div className="grid gap-2 rounded-lg border border-(--border-muted) bg-(--bg-soft) p-3 md:grid-cols-[1fr_1fr_1fr_auto]">
      <select
        aria-label="Champ"
        value={node.field}
        onChange={(event) =>
          onUpdate(path, (current) =>
            isGroup(current) ? current : { ...current, field: event.target.value },
          )
        }
        className="min-w-0 rounded-lg border border-(--border-muted) bg-(--bg) px-3 py-2 text-sm"
      >
        {FIELDS.map(([value, label]) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </select>
      <select
        aria-label="Opérateur"
        value={node.operator}
        onChange={(event) =>
          onUpdate(path, (current) =>
            isGroup(current) ? current : { ...current, operator: event.target.value },
          )
        }
        className="min-w-0 rounded-lg border border-(--border-muted) bg-(--bg) px-3 py-2 text-sm"
      >
        {OPERATORS.map(([value, label]) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </select>
      {needsValue ? (
        <input
          aria-label="Valeur attendue"
          value={String(node.value ?? '')}
          onChange={(event) =>
            onUpdate(path, (current) =>
              isGroup(current) ? current : { ...current, value: event.target.value },
            )
          }
          placeholder="Valeur attendue"
          className="min-w-0 rounded-lg border border-(--border-muted) bg-(--bg) px-3 py-2 text-sm"
        />
      ) : (
        <span className="flex items-center text-xs text-(--text-muted)">Aucune valeur requise</span>
      )}
      <div className="flex items-center gap-2">
        <label className="flex items-center gap-1 text-xs text-(--text-muted)">
          <input
            type="checkbox"
            checked={Boolean(node.negate)}
            onChange={(event) =>
              onUpdate(path, (current) =>
                isGroup(current) ? current : { ...current, negate: event.target.checked },
              )
            }
          />{' '}
          Inverser
        </label>
        <label className="flex items-center gap-1 text-xs text-(--text-muted)">
          <input
            type="checkbox"
            checked={Boolean(node.required)}
            onChange={(event) =>
              onUpdate(path, (current) =>
                isGroup(current) ? current : { ...current, required: event.target.checked },
              )
            }
          />{' '}
          Obligatoire
        </label>
        {onRemove && (
          <button
            type="button"
            aria-label="Supprimer la condition"
            onClick={() => onRemove(path)}
            className="text-red-400"
          >
            ×
          </button>
        )}
      </div>
    </div>
  );
}

export const ScoringPage = ({ onShowToast }: ScoringPageProps) => {
  const [configuration, setConfiguration] = useState<ScoringConfigurationV2 | null>(null);
  const [original, setOriginal] = useState('');
  const [selectedFormatId, setSelectedFormatId] = useState<string | null>(null);
  const [selectedProfileId, setSelectedProfileId] = useState<string | null>(null);
  const [contentType, setContentType] = useState<'ebook' | 'audiobook'>('ebook');
  const [metadataText, setMetadataText] = useState(
    '{"language":"fr","format":"epub","title":"Mon livre"}',
  );
  const [currentScoreText, setCurrentScoreText] = useState('');
  const [simulation, setSimulation] = useState<ScoringSimulationResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [simulating, setSimulating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const result = await getScoringConfigurationV2();
      setConfiguration(result);
      setOriginal(JSON.stringify(result));
      setSelectedFormatId(result.custom_formats[0]?.id ?? null);
      setSelectedProfileId(
        result.profiles.find((item) => item.content_type === 'ebook')?.id ?? null,
      );
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Impossible de charger la configuration.');
    } finally {
      setLoading(false);
    }
  }, []);

  useMountEffect(() => {
    void load();
  });

  const hasChanges = useMemo(
    () => configuration !== null && JSON.stringify(configuration) !== original,
    [configuration, original],
  );

  const selectedFormat =
    configuration?.custom_formats.find((item) => item.id === selectedFormatId) ?? null;
  const visibleProfiles = useMemo(
    () => configuration?.profiles.filter((item) => item.content_type === contentType) ?? [],
    [configuration, contentType],
  );
  const activeProfileId = visibleProfiles.some((item) => item.id === selectedProfileId)
    ? selectedProfileId
    : (visibleProfiles[0]?.id ?? null);
  const activeProfile = visibleProfiles.find((item) => item.id === activeProfileId) ?? null;

  const updateFormat = (
    id: string,
    updater: (
      format: ScoringConfigurationV2['custom_formats'][number],
    ) => ScoringConfigurationV2['custom_formats'][number],
  ) => {
    setConfiguration((current) =>
      current
        ? {
            ...current,
            custom_formats: current.custom_formats.map((item) =>
              item.id === id ? updater(item) : item,
            ),
          }
        : current,
    );
  };

  const updateProfile = (
    id: string,
    updater: (
      profile: ScoringConfigurationV2['profiles'][number],
    ) => ScoringConfigurationV2['profiles'][number],
  ) => {
    setConfiguration((current) =>
      current
        ? {
            ...current,
            profiles: current.profiles.map((item) => (item.id === id ? updater(item) : item)),
          }
        : current,
    );
  };

  const handleSave = async () => {
    if (!configuration) return;
    setSaving(true);
    try {
      const result = await saveScoringConfigurationV2(configuration);
      setOriginal(JSON.stringify(configuration));
      onShowToast?.(result.message, 'success');
    } catch (err) {
      onShowToast?.(
        err instanceof Error ? err.message : 'Impossible d’enregistrer la configuration.',
        'error',
      );
    } finally {
      setSaving(false);
    }
  };

  const handleSimulation = async () => {
    if (!configuration) return;
    setSimulating(true);
    setSimulation(null);
    try {
      const parsedMetadata: unknown = JSON.parse(metadataText);
      if (
        typeof parsedMetadata !== 'object' ||
        parsedMetadata === null ||
        Array.isArray(parsedMetadata)
      ) {
        throw new Error('Les métadonnées doivent être un objet JSON.');
      }
      const metadata = Object.fromEntries(Object.entries(parsedMetadata));
      const currentScores: Record<string, number> = {};
      if (currentScoreText.trim()) {
        const parsed = Number(currentScoreText);
        if (!Number.isFinite(parsed)) throw new Error('Le score actuel doit être un nombre.');
        visibleProfiles.forEach((profile) => {
          currentScores[profile.id] = parsed;
        });
      }
      const result = await simulateScoringV2({
        configuration,
        content_type: contentType,
        metadata,
        current_scores: currentScores,
      });
      setSimulation(result);
    } catch (err) {
      onShowToast?.(err instanceof Error ? err.message : 'La simulation a échoué.', 'error');
    } finally {
      setSimulating(false);
    }
  };

  const addFormat = () => {
    if (!configuration) return;
    const id = `format-${Date.now()}`;
    const format = {
      id,
      name: 'Nouveau format',
      description: '',
      enabled: true,
      content_types: [contentType] as Array<'ebook' | 'audiobook'>,
      conditions: newGroup(),
    };
    setConfiguration({
      ...configuration,
      custom_formats: [...configuration.custom_formats, format],
      profiles: configuration.profiles.map((profile) =>
        profile.content_type === contentType
          ? {
              ...profile,
              format_scores: [...profile.format_scores, { format_id: id, score: 0, enabled: true }],
            }
          : profile,
      ),
    });
    setSelectedFormatId(id);
  };

  const addProfile = () => {
    if (!configuration) return;
    const id = `profil-${Date.now()}`;
    const profile = {
      id,
      name: 'Nouveau profil',
      content_type: contentType,
      enabled: false,
      format_scores: configuration.custom_formats
        .filter((item) => item.content_types.includes(contentType))
        .map((item) => ({ format_id: item.id, score: 0, enabled: true })),
      minimum_score: 0,
      target_score: 0,
      minimum_improvement: 0,
    };
    setConfiguration({ ...configuration, profiles: [...configuration.profiles, profile] });
    setSelectedProfileId(id);
  };

  if (loading)
    return (
      <div className="flex min-h-64 items-center justify-center text-sm text-(--text-muted)">
        Chargement de la notation…
      </div>
    );
  if (error || !configuration)
    return (
      <div
        role="alert"
        className="rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-400"
      >
        {error ?? 'Configuration indisponible.'}
      </div>
    );

  return (
    <div className="mx-auto w-full max-w-7xl space-y-6 pb-12">
      <header className="rounded-2xl border border-violet-500/20 bg-gradient-to-br from-violet-500/15 via-(--bg-soft) to-(--bg) p-6 sm:p-8">
        <p className="mb-1 text-xs font-semibold tracking-[0.18em] text-violet-400 uppercase">
          Administration
        </p>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">
              Notation des publications
            </h1>
            <p className="mt-2 max-w-3xl text-sm leading-6 text-(--text-muted)">
              Créez vos formats et profils : le moteur V2 classe directement les résultats Prowlarr,
              sans modifier les téléchargements en cours.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void handleSave()}
            disabled={!hasChanges || saving}
            className="rounded-xl bg-violet-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-violet-500 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {saving ? 'Enregistrement…' : 'Enregistrer les modifications'}
          </button>
        </div>
        <div className="mt-4 flex flex-wrap gap-2 text-xs">
          <span className="rounded-full bg-amber-500/15 px-3 py-1.5 text-amber-300">
            Nouveau moteur indépendant
          </span>
          <span className="rounded-full bg-(--bg-soft) px-3 py-1.5 text-(--text-muted)">
            Moteur V2 utilisé pour le classement Prowlarr
          </span>
        </div>
      </header>

      <section className="grid gap-3 sm:grid-cols-3">
        <article className="rounded-xl border border-(--border-muted) bg-(--bg-soft) p-4">
          <p className="text-2xl font-bold">{configuration.custom_formats.length}</p>
          <p className="text-sm text-(--text-muted)">Formats personnalisés</p>
        </article>
        <article className="rounded-xl border border-(--border-muted) bg-(--bg-soft) p-4">
          <p className="text-2xl font-bold">
            {configuration.profiles.filter((item) => item.enabled).length}
          </p>
          <p className="text-sm text-(--text-muted)">Profils actifs</p>
        </article>
        <article className="rounded-xl border border-(--border-muted) bg-(--bg-soft) p-4">
          <p className="text-2xl font-bold">{configuration.profiles.length}</p>
          <p className="text-sm text-(--text-muted)">Profils disponibles</p>
        </article>
      </section>

      <section className="space-y-4 rounded-2xl border border-(--border-muted) bg-(--bg-soft) p-4 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold">Formats personnalisés</h2>
            <p className="text-sm text-(--text-muted)">
              Définissez une seule fois les critères, puis réutilisez-les dans plusieurs profils.
            </p>
          </div>
          <button
            type="button"
            onClick={addFormat}
            className="rounded-lg border border-violet-500/40 px-3 py-2 text-sm text-violet-300 hover:bg-violet-500/10"
          >
            + Créer un format
          </button>
        </div>
        <div className="grid gap-4 lg:grid-cols-[260px_minmax(0,1fr)]">
          <div className="space-y-2">
            {configuration.custom_formats.map((format) => (
              <button
                key={format.id}
                type="button"
                onClick={() => setSelectedFormatId(format.id)}
                className={`w-full rounded-xl border p-3 text-left transition-colors ${selectedFormatId === format.id ? 'border-violet-500/60 bg-violet-500/10' : 'border-(--border-muted) bg-(--bg) hover:bg-(--bg-soft)'}`}
              >
                <span className="flex items-center justify-between gap-2 text-sm font-medium">
                  <span className="truncate">{format.name}</span>
                  <span
                    className={`h-2 w-2 rounded-full ${format.enabled ? 'bg-emerald-400' : 'bg-gray-500'}`}
                  />
                </span>
                <span className="mt-1 block text-xs text-(--text-muted)">
                  {format.content_types
                    .map((type) => (type === 'ebook' ? 'Ebooks' : 'Livres audio'))
                    .join(' · ')}
                </span>
              </button>
            ))}
          </div>
          {selectedFormat ? (
            <div className="min-w-0 space-y-4 rounded-xl border border-(--border-muted) bg-(--bg) p-4">
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="space-y-1 text-sm">
                  <span className="text-(--text-muted)">Nom du format</span>
                  <input
                    value={selectedFormat.name}
                    onChange={(event) =>
                      updateFormat(selectedFormat.id, (item) => ({
                        ...item,
                        name: event.target.value,
                      }))
                    }
                    className="w-full rounded-lg border border-(--border-muted) bg-(--bg-soft) px-3 py-2"
                  />
                </label>
                <label className="flex items-center gap-2 self-end pb-2 text-sm">
                  <input
                    type="checkbox"
                    checked={selectedFormat.enabled}
                    onChange={(event) =>
                      updateFormat(selectedFormat.id, (item) => ({
                        ...item,
                        enabled: event.target.checked,
                      }))
                    }
                  />{' '}
                  Format actif
                </label>
                <label className="space-y-1 text-sm sm:col-span-2">
                  <span className="text-(--text-muted)">Description</span>
                  <input
                    value={selectedFormat.description}
                    onChange={(event) =>
                      updateFormat(selectedFormat.id, (item) => ({
                        ...item,
                        description: event.target.value,
                      }))
                    }
                    className="w-full rounded-lg border border-(--border-muted) bg-(--bg-soft) px-3 py-2"
                  />
                </label>
              </div>
              <div className="flex flex-wrap gap-4 text-sm">
                {(['ebook', 'audiobook'] as const).map((type) => (
                  <label key={type} className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={selectedFormat.content_types.includes(type)}
                      onChange={(event) => {
                        const nextTypes = event.target.checked
                          ? [...selectedFormat.content_types, type]
                          : selectedFormat.content_types.filter((value) => value !== type);
                        if (nextTypes.length === 0) return;
                        updateFormat(selectedFormat.id, (item) => ({
                          ...item,
                          content_types: nextTypes,
                        }));
                        setConfiguration((current) =>
                          current
                            ? {
                                ...current,
                                profiles: current.profiles.map((profile) => {
                                  if (profile.content_type !== type) return profile;
                                  const format_scores = event.target.checked
                                    ? [
                                        ...profile.format_scores,
                                        { format_id: selectedFormat.id, score: 0, enabled: true },
                                      ]
                                    : profile.format_scores.filter(
                                        (score) => score.format_id !== selectedFormat.id,
                                      );
                                  return { ...profile, format_scores };
                                }),
                              }
                            : current,
                        );
                      }}
                    />
                    {type === 'ebook' ? 'Ebooks' : 'Livres audio'}
                  </label>
                ))}
              </div>
              <div>
                <h3 className="mb-2 text-sm font-semibold">Conditions de correspondance</h3>
                <ConditionEditor
                  node={selectedFormat.conditions}
                  path={[]}
                  onUpdate={(path, updater) =>
                    updateFormat(selectedFormat.id, (item) => ({
                      ...item,
                      conditions: updateNodeAtPath(item.conditions, path, updater),
                    }))
                  }
                />
              </div>
              <button
                type="button"
                onClick={() => {
                  setConfiguration((current) =>
                    current
                      ? {
                          ...current,
                          custom_formats: current.custom_formats.filter(
                            (item) => item.id !== selectedFormat.id,
                          ),
                          profiles: current.profiles.map((profile) => ({
                            ...profile,
                            format_scores: profile.format_scores.filter(
                              (score) => score.format_id !== selectedFormat.id,
                            ),
                          })),
                        }
                      : current,
                  );
                  setSelectedFormatId(null);
                }}
                className="text-xs text-red-400 hover:text-red-300"
              >
                Supprimer ce format et ses affectations
              </button>
            </div>
          ) : (
            <div className="rounded-xl border border-dashed border-(--border-muted) p-8 text-center text-sm text-(--text-muted)">
              Sélectionnez un format ou créez-en un.
            </div>
          )}
        </div>
      </section>

      <section className="space-y-4 rounded-2xl border border-(--border-muted) bg-(--bg-soft) p-4 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold">Profils de classement</h2>
            <p className="text-sm text-(--text-muted)">
              Chaque profil attribue ses propres points aux formats partagés.
            </p>
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => setContentType('ebook')}
              className={`rounded-lg px-3 py-2 text-sm ${contentType === 'ebook' ? 'bg-violet-600 text-white' : 'bg-(--bg) text-(--text-muted)'}`}
            >
              Ebooks
            </button>
            <button
              type="button"
              onClick={() => setContentType('audiobook')}
              className={`rounded-lg px-3 py-2 text-sm ${contentType === 'audiobook' ? 'bg-violet-600 text-white' : 'bg-(--bg) text-(--text-muted)'}`}
            >
              Livres audio
            </button>
            <button
              type="button"
              onClick={addProfile}
              className="rounded-lg border border-violet-500/40 px-3 py-2 text-sm text-violet-300"
            >
              + Profil
            </button>
          </div>
        </div>
        <div className="grid gap-4 lg:grid-cols-[240px_minmax(0,1fr)]">
          <div className="space-y-2">
            {visibleProfiles.map((profile) => (
              <button
                key={profile.id}
                type="button"
                onClick={() => setSelectedProfileId(profile.id)}
                className={`w-full rounded-xl border p-3 text-left ${selectedProfileId === profile.id ? 'border-violet-500/60 bg-violet-500/10' : 'border-(--border-muted) bg-(--bg)'}`}
              >
                <span className="block text-sm font-medium">{profile.name}</span>
                <span className="mt-1 text-xs text-(--text-muted)">
                  {profile.enabled ? 'Activé' : 'Désactivé'}
                </span>
              </button>
            ))}
          </div>
          {activeProfile ? (
            <div className="space-y-4 rounded-xl border border-(--border-muted) bg-(--bg) p-4">
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="space-y-1 text-sm">
                  <span className="text-(--text-muted)">Nom du profil</span>
                  <input
                    value={activeProfile.name}
                    onChange={(event) =>
                      updateProfile(activeProfile.id, (item) => ({
                        ...item,
                        name: event.target.value,
                      }))
                    }
                    className="w-full rounded-lg border border-(--border-muted) bg-(--bg-soft) px-3 py-2"
                  />
                </label>
                <label className="flex items-center gap-2 self-end pb-2 text-sm">
                  <input
                    type="checkbox"
                    checked={activeProfile.enabled}
                    onChange={(event) => {
                      const enabled = event.target.checked;
                      setConfiguration((current) =>
                        current
                          ? {
                              ...current,
                              profiles: current.profiles.map((item) =>
                                item.content_type === activeProfile.content_type
                                  ? { ...item, enabled: enabled && item.id === activeProfile.id }
                                  : item,
                              ),
                            }
                          : current,
                      );
                    }}
                  />{' '}
                  Utiliser ce profil pour le classement réel
                </label>
              </div>
              <div className="grid gap-3 sm:grid-cols-3">
                {(
                  [
                    ['minimum_score', 'Score minimum'],
                    ['target_score', 'Score cible'],
                    ['minimum_improvement', 'Amélioration minimale'],
                  ] as const
                ).map(([key, label]) => (
                  <label key={key} className="space-y-1 text-sm">
                    <span className="text-(--text-muted)">{label}</span>
                    <input
                      type="number"
                      value={activeProfile[key]}
                      onChange={(event) =>
                        updateProfile(activeProfile.id, (item) => ({
                          ...item,
                          [key]: Number(event.target.value),
                        }))
                      }
                      className="w-full rounded-lg border border-(--border-muted) bg-(--bg-soft) px-3 py-2"
                    />
                  </label>
                ))}
              </div>
              <div>
                <h3 className="mb-2 text-sm font-semibold">Points attribués aux formats</h3>
                <div className="space-y-2">
                  {activeProfile.format_scores.map((assignment) => {
                    const format = configuration.custom_formats.find(
                      (item) => item.id === assignment.format_id,
                    );
                    if (!format) return null;
                    return (
                      <div
                        key={assignment.format_id}
                        className="grid items-center gap-3 rounded-lg border border-(--border-muted) p-3 sm:grid-cols-[minmax(0,1fr)_100px_auto]"
                      >
                        <div>
                          <p className="text-sm font-medium">{format.name}</p>
                          <p className="text-xs text-(--text-muted)">
                            {format.enabled ? 'Format actif' : 'Format désactivé'}
                          </p>
                        </div>
                        <input
                          aria-label={`Points pour ${format.name}`}
                          type="number"
                          value={assignment.score}
                          onChange={(event) =>
                            updateProfile(activeProfile.id, (item) => ({
                              ...item,
                              format_scores: item.format_scores.map((score) =>
                                score.format_id === assignment.format_id
                                  ? { ...score, score: Number(event.target.value) }
                                  : score,
                              ),
                            }))
                          }
                          className="w-full rounded-lg border border-(--border-muted) bg-(--bg-soft) px-3 py-2 text-sm"
                        />
                        <label className="flex items-center gap-2 text-xs text-(--text-muted)">
                          <input
                            type="checkbox"
                            checked={assignment.enabled}
                            onChange={(event) =>
                              updateProfile(activeProfile.id, (item) => ({
                                ...item,
                                format_scores: item.format_scores.map((score) =>
                                  score.format_id === assignment.format_id
                                    ? { ...score, enabled: event.target.checked }
                                    : score,
                                ),
                              }))
                            }
                          />{' '}
                          Pris en compte
                        </label>
                      </div>
                    );
                  })}
                </div>
              </div>
              <button
                type="button"
                onClick={() => {
                  setConfiguration((current) =>
                    current
                      ? {
                          ...current,
                          profiles: current.profiles.filter((item) => item.id !== activeProfile.id),
                        }
                      : current,
                  );
                  setSelectedProfileId(null);
                }}
                className="text-xs text-red-400"
              >
                Supprimer ce profil
              </button>
            </div>
          ) : (
            <div className="rounded-xl border border-dashed border-(--border-muted) p-8 text-center text-sm text-(--text-muted)">
              Sélectionnez un profil ou créez-en un.
            </div>
          )}
        </div>
      </section>

      <section className="space-y-4 rounded-2xl border border-(--border-muted) bg-(--bg-soft) p-4 sm:p-6">
        <div>
          <h2 className="text-lg font-semibold">Simulateur de classement</h2>
          <p className="text-sm text-(--text-muted)">
            Testez les profils avec les métadonnées d'une publication. Les profils désactivés sont
            également simulés, sans être activés.
          </p>
        </div>
        <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
          <div className="space-y-3">
            <label className="block space-y-1 text-sm">
              <span className="text-(--text-muted)">Métadonnées de la publication (JSON)</span>
              <textarea
                rows={6}
                value={metadataText}
                onChange={(event) => setMetadataText(event.target.value)}
                className="w-full rounded-lg border border-(--border-muted) bg-(--bg) p-3 font-mono text-xs"
              />
            </label>
            <label className="block space-y-1 text-sm">
              <span className="text-(--text-muted)">
                Score de la version actuelle (facultatif, commun aux profils)
              </span>
              <input
                type="number"
                value={currentScoreText}
                onChange={(event) => setCurrentScoreText(event.target.value)}
                placeholder="Laisser vide pour ignorer l'amélioration minimale"
                className="w-full rounded-lg border border-(--border-muted) bg-(--bg) px-3 py-2"
              />
            </label>
            <button
              type="button"
              onClick={() => void handleSimulation()}
              disabled={simulating}
              className="rounded-lg bg-violet-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-violet-500 disabled:opacity-50"
            >
              {simulating ? 'Simulation…' : 'Lancer la simulation'}
            </button>
          </div>
          <div className="space-y-3">
            {simulation ? (
              simulation.profiles.map((profile) => (
                <article
                  key={profile.profile_id}
                  className="rounded-xl border border-(--border-muted) bg-(--bg) p-3"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="font-semibold">{profile.profile_name}</h3>
                    <span
                      className={`rounded-full px-2 py-1 text-xs ${profile.enabled ? 'bg-emerald-500/15 text-emerald-300' : 'bg-gray-500/15 text-(--text-muted)'}`}
                    >
                      {profile.enabled ? 'Activé' : 'Aperçu uniquement'}
                    </span>
                  </div>
                  <div className="mt-2 flex flex-wrap items-baseline gap-2">
                    <strong className="text-2xl tabular-nums">{profile.known_score} pts</strong>
                    <span className="text-xs text-(--text-muted)">
                      Fourchette : {profile.minimum_possible_score} à{' '}
                      {profile.maximum_possible_score}
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-(--text-muted)">
                    Décision :{' '}
                    {(
                      {
                        below_minimum: 'Sous le minimum',
                        acceptable: 'Acceptable',
                        target_reached: 'Objectif atteint',
                        improvement_too_small: 'Amélioration insuffisante',
                        unknown: 'Résultat incertain',
                      } as Record<string, string>
                    )[profile.decision] ?? profile.decision}
                  </p>
                  <div className="mt-3 space-y-1">
                    {profile.breakdown.map((entry) => (
                      <div key={entry.format_id} className="flex justify-between gap-2 text-xs">
                        <span className="truncate text-(--text-muted)">
                          {entry.format_name} · {entry.state ?? entry.skipped_reason}
                        </span>
                        <strong className="tabular-nums">
                          {entry.contribution > 0 ? '+' : ''}
                          {entry.contribution}
                        </strong>
                      </div>
                    ))}
                  </div>
                </article>
              ))
            ) : (
              <div className="flex min-h-40 items-center justify-center rounded-xl border border-dashed border-(--border-muted) p-6 text-center text-sm text-(--text-muted)">
                Les résultats détaillés apparaîtront ici après la simulation.
              </div>
            )}
          </div>
        </div>
      </section>
      {hasChanges && (
        <p className="text-right text-xs text-amber-300">Modifications non enregistrées</p>
      )}
    </div>
  );
};
