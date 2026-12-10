/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect } from "react";
import { observer } from "mobx-react";
import { Controller, useForm } from "react-hook-form";
// plane imports
import { useTranslation } from "@plane/i18n";
import { setToast } from "@plane/blocks/toast";
import type { IUserEmailNotificationSettings } from "@plane/types";
import { Switch } from "@makeplane/propel/components/switch";
// components
import { SettingsControlItem } from "@/components/settings/control-item";
// services
import { UserService } from "@/services/user.service";

type Props = {
  data: IUserEmailNotificationSettings;
};

// services
const userService = new UserService();

export const NotificationsProfileSettingsForm = observer(function NotificationsProfileSettingsForm(props: Props) {
  const { data } = props;
  // translation
  const { t } = useTranslation();
  // form data
  const { control, reset } = useForm<IUserEmailNotificationSettings>({
    defaultValues: {
      netchat_enabled: true,
      netchat_mention: true,
      netchat_assign: true,
      netchat_comment: true,
      netchat_invite: true,
      ...data,
    },
  });

  const handleSettingChange = async (key: keyof IUserEmailNotificationSettings, value: boolean) => {
    try {
      await userService.updateCurrentUserEmailNotificationSettings({
        [key]: value,
      });
      setToast({
        title: t("success"),
        type: "success",
        message: t("email_notification_setting_updated_successfully"),
      });
    } catch (_error) {
      setToast({
        title: t("error"),
        type: "error",
        message: t("failed_to_update_email_notification_setting"),
      });
    }
  };

  useEffect(() => {
    reset(data);
  }, [reset, data]);

  return (
    <div className="flex flex-col gap-y-1">
      <SettingsControlItem
        title={t("property_changes")}
        description={t("property_changes_description")}
        control={
          <Controller
            control={control}
            name="property_change"
            render={({ field: { value, onChange } }) => (
              <Switch
                size="sm"
                checked={value}
                onCheckedChange={(newValue) => {
                  onChange(newValue);
                  void handleSettingChange("property_change", newValue);
                }}
                aria-label={t("property_changes")}
              />
            )}
          />
        }
      />
      <SettingsControlItem
        title={t("state_change")}
        description={t("state_change_description")}
        control={
          <Controller
            control={control}
            name="state_change"
            render={({ field: { value, onChange } }) => (
              <Switch
                size="sm"
                checked={value}
                onCheckedChange={(newValue) => {
                  onChange(newValue);
                  void handleSettingChange("state_change", newValue);
                }}
                aria-label={t("state_change")}
              />
            )}
          />
        }
      />
      <div className="border-l-3 border-subtle-1 pl-3">
        <SettingsControlItem
          title={t("issue_completed")}
          description={t("issue_completed_description")}
          control={
            <Controller
              control={control}
              name="issue_completed"
              render={({ field: { value, onChange } }) => (
                <Switch
                  size="sm"
                  checked={value}
                  onCheckedChange={(newValue) => {
                    onChange(newValue);
                    void handleSettingChange("issue_completed", newValue);
                  }}
                  aria-label={t("issue_completed")}
                />
              )}
            />
          }
        />
      </div>
      <SettingsControlItem
        title={t("comments")}
        description={t("comments_description")}
        control={
          <Controller
            control={control}
            name="comment"
            render={({ field: { value, onChange } }) => (
              <Switch
                size="sm"
                checked={value}
                onCheckedChange={(newValue) => {
                  onChange(newValue);
                  void handleSettingChange("comment", newValue);
                }}
                aria-label={t("comments")}
              />
            )}
          />
        }
      />
      <SettingsControlItem
        title={t("mentions")}
        description={t("mentions_description")}
        control={
          <Controller
            control={control}
            name="mention"
            render={({ field: { value, onChange } }) => (
              <Switch
                size="sm"
                checked={value}
                onCheckedChange={(newValue) => {
                  onChange(newValue);
                  void handleSettingChange("mention", newValue);
                }}
                aria-label={t("mentions")}
              />
            )}
          />
        }
      />
      <div className="mt-6 border-t border-subtle-1 pt-4">
        <h4 className="text-lg font-semibold">{t("netchat_notifications")}</h4>
        <p className="text-sm text-custom-text-200">{t("netchat_notifications_description")}</p>
      </div>
      <SettingsControlItem
        title={t("netchat_enabled")}
        description={t("netchat_enabled_description")}
        control={
          <Controller
            control={control}
            name="netchat_enabled"
            render={({ field: { value, onChange } }) => (
              <Switch
                size="sm"
                checked={value ?? true}
                onCheckedChange={(newValue) => {
                  onChange(newValue);
                  void handleSettingChange("netchat_enabled", newValue);
                }}
                aria-label={t("netchat_enabled")}
              />
            )}
          />
        }
      />
      <SettingsControlItem
        title={t("netchat_mention")}
        description={t("netchat_mention_description")}
        control={
          <Controller
            control={control}
            name="netchat_mention"
            render={({ field: { value, onChange } }) => (
              <Switch
                size="sm"
                checked={value ?? true}
                onCheckedChange={(newValue) => {
                  onChange(newValue);
                  void handleSettingChange("netchat_mention", newValue);
                }}
                aria-label={t("netchat_mention")}
              />
            )}
          />
        }
      />
      <SettingsControlItem
        title={t("netchat_assign")}
        description={t("netchat_assign_description")}
        control={
          <Controller
            control={control}
            name="netchat_assign"
            render={({ field: { value, onChange } }) => (
              <Switch
                size="sm"
                checked={value ?? true}
                onCheckedChange={(newValue) => {
                  onChange(newValue);
                  void handleSettingChange("netchat_assign", newValue);
                }}
                aria-label={t("netchat_assign")}
              />
            )}
          />
        }
      />
      <SettingsControlItem
        title={t("netchat_comment")}
        description={t("netchat_comment_description")}
        control={
          <Controller
            control={control}
            name="netchat_comment"
            render={({ field: { value, onChange } }) => (
              <Switch
                size="sm"
                checked={value ?? true}
                onCheckedChange={(newValue) => {
                  onChange(newValue);
                  void handleSettingChange("netchat_comment", newValue);
                }}
                aria-label={t("netchat_comment")}
              />
            )}
          />
        }
      />
      <SettingsControlItem
        title={t("netchat_invite")}
        description={t("netchat_invite_description")}
        control={
          <Controller
            control={control}
            name="netchat_invite"
            render={({ field: { value, onChange } }) => (
              <Switch
                size="sm"
                checked={value ?? true}
                onCheckedChange={(newValue) => {
                  onChange(newValue);
                  void handleSettingChange("netchat_invite", newValue);
                }}
                aria-label={t("netchat_invite")}
              />
            )}
          />
        }
      />
    </div>
  );
});
