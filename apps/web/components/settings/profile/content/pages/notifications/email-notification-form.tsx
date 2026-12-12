/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useRef, useState } from "react";
import { observer } from "mobx-react";
import { Controller, useForm } from "react-hook-form";
// plane imports
import { useTranslation } from "@plane/i18n";
import { setToast } from "@plane/blocks/toast";
import type { IUserEmailNotificationSettings } from "@plane/types";
import { cn } from "@plane/utils";
import { Switch } from "@makeplane/propel/components/switch";
// components
import { SettingsControlItem } from "@/components/settings/control-item";
import { ProfileSettingsHeading } from "@/components/settings/profile/heading";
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
  const { control, reset, watch, setValue } = useForm<IUserEmailNotificationSettings>({
    defaultValues: {
      netchat_enabled: true,
      netchat_mention: true,
      netchat_assign: true,
      netchat_comment: true,
      netchat_invite: true,
      ...data,
    },
  });
  const isNetChatEnabled = watch("netchat_enabled") ?? true;
  const [savingKeys, setSavingKeys] = useState<Partial<Record<keyof IUserEmailNotificationSettings, boolean>>>({});
  const inFlightKeysRef = useRef<Set<keyof IUserEmailNotificationSettings>>(new Set());

  const handleSettingChange = async (key: keyof IUserEmailNotificationSettings, value: boolean) => {
    if (inFlightKeysRef.current.has(key)) return;
    inFlightKeysRef.current.add(key);
    setSavingKeys((prev) => ({ ...prev, [key]: true }));
    const isNetChatSetting = key.startsWith("netchat_");
    try {
      await userService.updateCurrentUserEmailNotificationSettings({
        [key]: value,
      });
      setToast({
        title: t("success"),
        type: "success",
        message: t(
          isNetChatSetting
            ? "netchat_notification_setting_updated_successfully"
            : "email_notification_setting_updated_successfully"
        ),
      });
    } catch (_error) {
      setValue(key, !value);
      setToast({
        title: t("error"),
        type: "error",
        message: t(
          isNetChatSetting
            ? "failed_to_update_netchat_notification_setting"
            : "failed_to_update_email_notification_setting"
        ),
      });
    } finally {
      inFlightKeysRef.current.delete(key);
      setSavingKeys((prev) => ({ ...prev, [key]: false }));
    }
  };

  const renderSwitchControl = (
    key: keyof IUserEmailNotificationSettings,
    ariaLabel: string,
    extraDisabled = false,
    defaultChecked?: boolean
  ) => (
    <Controller
      control={control}
      name={key}
      render={({ field: { value, onChange } }) => (
        <Switch
          size="sm"
          disabled={extraDisabled || Boolean(savingKeys[key])}
          checked={defaultChecked !== undefined ? (value ?? defaultChecked) : value}
          onCheckedChange={(newValue) => {
            if (inFlightKeysRef.current.has(key)) return;
            onChange(newValue);
            void handleSettingChange(key, newValue);
          }}
          aria-label={ariaLabel}
        />
      )}
    />
  );

  useEffect(() => {
    reset({
      netchat_enabled: true,
      netchat_mention: true,
      netchat_assign: true,
      netchat_comment: true,
      netchat_invite: true,
      ...data,
    });
  }, [reset, data]);

  const isNetChatChildLocked = !isNetChatEnabled || Boolean(savingKeys.netchat_enabled);

  return (
    <div className="flex flex-col gap-y-1">
      <SettingsControlItem
        title={t("property_changes")}
        description={t("property_changes_description")}
        control={renderSwitchControl("property_change", t("property_changes"))}
      />
      <SettingsControlItem
        title={t("state_change")}
        description={t("state_change_description")}
        control={renderSwitchControl("state_change", t("state_change"))}
      />
      <div className="border-l-3 border-subtle-1 pl-3">
        <SettingsControlItem
          title={t("issue_completed")}
          description={t("issue_completed_description")}
          control={renderSwitchControl("issue_completed", t("issue_completed"))}
        />
      </div>
      <SettingsControlItem
        title={t("comments")}
        description={t("comments_description")}
        control={renderSwitchControl("comment", t("comments"))}
      />
      <SettingsControlItem
        title={t("mentions")}
        description={t("mentions_description")}
        control={renderSwitchControl("mention", t("mentions"))}
      />
      <ProfileSettingsHeading
        className="mt-8 flex-row items-center border-t border-subtle-1 pt-6"
        title={t("netchat_notifications")}
        description={t("netchat_notifications_description")}
        control={renderSwitchControl("netchat_enabled", t("netchat_enabled"), false, true)}
      />
      <div className={cn("mt-5 flex flex-col gap-y-1", { "opacity-50": !isNetChatEnabled })}>
        <SettingsControlItem
          title={t("netchat_mention")}
          description={t("netchat_mention_description")}
          control={renderSwitchControl("netchat_mention", t("netchat_mention"), isNetChatChildLocked, true)}
        />
        <SettingsControlItem
          title={t("netchat_assign")}
          description={t("netchat_assign_description")}
          control={renderSwitchControl("netchat_assign", t("netchat_assign"), isNetChatChildLocked, true)}
        />
        <SettingsControlItem
          title={t("netchat_comment")}
          description={t("netchat_comment_description")}
          control={renderSwitchControl("netchat_comment", t("netchat_comment"), isNetChatChildLocked, true)}
        />
        <SettingsControlItem
          title={t("netchat_invite")}
          description={t("netchat_invite_description")}
          control={renderSwitchControl("netchat_invite", t("netchat_invite"), isNetChatChildLocked, true)}
        />
      </div>
    </div>
  );
});
