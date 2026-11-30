import portraits from './assets/patient-portraits.jpg'

const ageGroups = ['youth', 'adult', 'middle-aged', 'senior'] as const
const portraitIds = ageGroups.flatMap((group) => [
  `portrait-${group}-female-1`,
  `portrait-${group}-female-2`,
  `portrait-${group}-male-1`,
  `portrait-${group}-male-2`,
])

export function patientPortraitOptions(age: number | null, sex: string) {
  const ageGroup = age === null ? 1 : age < 18 ? 0 : age < 40 ? 1 : age < 60 ? 2 : 3
  const options = portraitIds.slice(ageGroup * 4, (ageGroup + 1) * 4)
  if (sex === 'female' || sex === 'male') {
    return options.filter((id) => id.includes(`-${sex}-`))
  }
  return options
}

export function hasPatientPortrait(id?: string): id is string {
  return id !== undefined && portraitIds.includes(id)
}

export function PatientPortrait({ id }: { id: string }) {
  const index = portraitIds.indexOf(id)
  const column = index % 4
  const row = Math.floor(index / 4)

  return (
    <span
      aria-hidden="true"
      className="patient-portrait"
      style={{
        backgroundImage: `url("${portraits}")`,
        backgroundPosition: `${column * 100 / 3}% ${row * 100 / 3}%`,
      }}
    />
  )
}
