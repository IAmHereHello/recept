import { stepSegments } from '../lib/stepIngredients'

// Step text with ingredient quantities: "Fruit de **ui** (1 stuks) glazig".
export function StepText({ text, ingredients, factor = 1 }) {
  const segs = stepSegments(text, ingredients, factor)
  return (
    <>
      {segs.map((s, i) =>
        s.type === 'text' ? (
          <span key={i}>{s.text}</span>
        ) : (
          <span key={i} data-testid="step-ingredient">
            <strong className="font-semibold">{s.text}</strong>
            {s.quantity && <span className="text-amber-700 font-medium"> ({s.quantity})</span>}
          </span>
        ),
      )}
    </>
  )
}
