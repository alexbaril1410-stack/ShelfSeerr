import type {
  SettingsField,
  SelectFieldConfig,
  MultiSelectFieldConfig,
  OrderableListFieldConfig,
  TableFieldConfig,
  CustomComponentFieldConfig,
} from '../../types/settings';

type Translate = (value: string) => string;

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

  const base = {
    ...field,
    label: t(field.label),
    description: field.description ? t(field.description) : undefined,
    disabledReason: field.disabledReason ? t(field.disabledReason) : undefined,
    ...('placeholder' in field
      ? { placeholder: field.placeholder ? t(field.placeholder) : undefined }
      : {}),
  };

  switch (field.type) {
    case 'SelectField':
      return {
        ...base,
        options: field.options.map((option) => translateOption(option, t)),
      } satisfies SelectFieldConfig;
    case 'MultiSelectField':
      return {
        ...base,
        options: field.options.map((option) => translateOption(option, t)),
      } satisfies MultiSelectFieldConfig;
    case 'OrderableListField':
      return {
        ...base,
        options: field.options.map((option) => translateOption(option, t)),
      } satisfies OrderableListFieldConfig;
    case 'TableField':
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
      } satisfies TableFieldConfig;
    case 'CustomComponentField':
      return {
        ...base,
        boundFields: field.boundFields?.map((boundField) =>
          translateSettingsField(boundField, t),
        ),
      } satisfies CustomComponentFieldConfig;
    case 'TextField':
    case 'PasswordField':
    case 'NumberField':
    case 'CheckboxField':
    case 'TagListField':
    case 'ActionButton':
      return base;
    default:
      throw new Error(`Unsupported settings field type: ${field.type}`);
  }
};
