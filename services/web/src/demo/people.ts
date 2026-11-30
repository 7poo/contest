export type DemoProfileId = "standard" | "steady_salary" | "variable_income" | "tight_budget";

export interface DemoPerson {
  participantId: string;
  profileId: DemoProfileId;
  name: string;
  profileLabel: string;
}

/** Fixed synthetic personas; financial data remains isolated by session/profile. */
export const DEMO_PEOPLE: DemoPerson[] = [
  { participantId: "person_an", profileId: "standard", name: "An", profileLabel: "Hồ sơ chuẩn" },
  { participantId: "person_binh", profileId: "steady_salary", name: "Bình", profileLabel: "Thu nhập ổn định" },
  { participantId: "person_chi", profileId: "variable_income", name: "Chi", profileLabel: "Thu nhập biến động" },
  { participantId: "person_dung", profileId: "tight_budget", name: "Dũng", profileLabel: "Ngân sách sát" },
];

/** All four fictional people are connected through one friend-group relationship. */
export const DEMO_RELATIONSHIP_GROUP = {
  id: "demo_friends",
  label: "Nhóm bạn Demo",
  relationshipLabel: "Bạn trong nhóm",
  memberIds: DEMO_PEOPLE.map((person) => person.participantId),
} as const;

export function personForProfile(profileId?: string): DemoPerson {
  return DEMO_PEOPLE.find((person) => person.profileId === profileId) ?? DEMO_PEOPLE[0]!;
}

export function personName(participantId: string, fallbackIndex = 0): string {
  return DEMO_PEOPLE.find((person) => person.participantId === participantId)?.name ?? `Người ${fallbackIndex + 1}`;
}

export function initialParticipants(profileId?: string): string[] {
  const currentPerson = personForProfile(profileId);
  const others = DEMO_PEOPLE.filter((person) => person.participantId !== currentPerson.participantId);
  return [currentPerson.participantId, others[0]!.participantId];
}
