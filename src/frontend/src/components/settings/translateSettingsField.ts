import type { SettingsField } from '../../types/settings';

type Translate = (value: string) => string;
type LabeledSettingsField = Exclude<SettingsField, { type: 'HeadingField' }>;

const translateOption = <T extends { label: string; description?: string; disabledReason?: string }>(
  option: T,
  t: Translate,
): T => ({
  ...option,
  label: t(option.label),
  description: option.description ? t(option.description) : undefined,
  disabledReason: option.disabledReason ? t(option.disabledReason) : undefined,
});

/**
 * Translate only presentation strings received from the settings API.
 * Keys, option values and persisted configuration data remain untouched.
 */
export const translateSettingsField = (
  field: SettingsField,
  t: Translate,
): SettingsField => {
  if (field.type === 'HeadingField') {
    return {
      ...field,
      title: t(field.title),
      description: field.description ? t(field.description) : undefined,
      descriptionByAuthMode: field.descriptionByAuthMode
        ? Object.fromEntries(
            Object.entries(field.descriptionByAuthMode).map(([mode, description]) => [
              mode,
              t(description),
            ]),
          )
        : undefined,
      linkText: field.linkText ? t(field.linkText) : undefined,
    };
  }

  const translateBase = <T extends LabeledSettingsField>(value: T) => ({
    ...value,
    label: t(value.label),
    description: value.description ? t(value.description) : undefined,
    disabledReason: value.disabledReason ? t(value.disabledReason) : undefined,
    ...('placeholder' in value
      ? { placeholder: value.placeholder ? t(value.placeholder) : undefined }
      : {}),
  });

  switch (field.type) {
    case 'SelectField': {
      const base = translateBase(field);
      return {
        ...base,
        options: field.options.map((option) => translateOption(option, t)),
      };
    }
    case 'MultiSelectField': {
      const base = translateBase(field);
      return {
        ...base,
        options: field.options.map((option) => translateOption(option, t)),
      };
    }
    case 'OrderableListField': {
      const base = translateBase(field);
      return {
        ...base,
        options: field.options.map((option) => translateOption(option, t)),
      };
    }
    case 'TableField': {
      const base = translateBase(field);
      return {
        ...base,
        addLabel: field.addLabel ? t(field.addLabel) : undefined,
        emptyMessage: field.emptyMessage ? t(field.emptyMessage) : undefined,
        columns: field.columns.map((column) => ({
          ...column,
          label: t(column.label),
          placeholder: column.placeholder ? t(column.placeholder) : undefined,
          options: column.options?.map((option) => ({
            ...option,
            label: t(option.label),
            description: option.description ? t(option.description) : undefined,
          })),
        })),
      };
    }
    case 'CustomComponentField': {
      const base = translateBase(field);
      return {
        ...base,
        boundFields: field.boundFields?.map((boundField) =>
          translateSettingsField(boundField, t),
        ),
      };
    }
    case 'TextField':
    case 'PasswordField':
    case 'NumberField':
    case 'CheckboxField':
    case 'TagListField':
    case 'ActionButton':
      return translateBase(field);
    default:
      throw new Error('Unsupported settings field type');
  }
};
