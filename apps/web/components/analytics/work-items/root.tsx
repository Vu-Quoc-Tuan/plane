/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import React from "react";
import AnalyticsWrapper from "../analytics-wrapper";
import CreatedVsResolved from "./created-vs-resolved";
import PMHealthSection from "./pm-health";

function WorkItems() {
  return (
    <AnalyticsWrapper i18nTitle="sidebar.work_items">
      <div className="flex flex-col gap-14">
        <PMHealthSection />
        <CreatedVsResolved />
      </div>
    </AnalyticsWrapper>
  );
}

export { WorkItems };
