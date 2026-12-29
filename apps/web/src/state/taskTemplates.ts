export const taskTemplates = [
  { title: 'Daily planning checklist', description: 'Review the commitments and constraints I provide. Return a prioritized checklist with deadlines, blockers, and decisions I need to make. List missing information separately.' },
  { title: 'Weekly project review', description: 'Review the supplied project records. Summarize completed work, open commitments, upcoming deadlines, and blockers. Cite the supplied records and identify gaps.' },
  { title: 'Review a spreadsheet', description: 'Review the spreadsheet I supply. Verify the requested checks, report discrepancies with sheet and cell references, and identify any checks that could not be completed.' },
  { title: 'Summarize meeting notes', description: 'Summarize the notes I supply. Extract recorded decisions, action items, owners, and dates. Flag unresolved questions and leave unrecorded details unspecified.' },
  { title: 'Review a specification', description: 'Review the specification I supply. Identify ambiguous requirements, missing acceptance criteria, and open decisions. Reference the relevant sections.' },
] as const
