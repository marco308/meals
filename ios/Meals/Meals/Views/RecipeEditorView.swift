import PhotosUI
import SwiftUI

/// Correcting a recipe in the app (issue #29).
///
/// Ingested recipes come from whatever JSON-LD the site published, and it is
/// often wrong in small ways — 4 servings when the page said 2, prep notes
/// stuck in an ingredient name, instructions full of site boilerplate. Until
/// now the only fixes were `curl` or delete-and-re-ingest, and re-ingesting
/// deliberately returns the cached recipe rather than re-parsing (Q3), so the
/// error was permanent.
///
/// `ingredients` is only sent when a line actually changed: that flag is what
/// makes the server re-sync every meal using the recipe, and a resync on every
/// title tweak is wasted work.
struct RecipeEditorView: View {
    @Environment(RecipeStore.self) private var store
    @Environment(ShoppingListStore.self) private var listStore
    @Environment(Session.self) private var session
    @Environment(\.dismiss) private var dismiss

    let onSaved: (Recipe) -> Void

    @State private var savedRecipe: Recipe
    @State private var title: String
    @State private var servings: String
    @State private var prepMinutes: String
    @State private var cookMinutes: String
    @State private var tags: String
    @State private var imageUrl: String
    @State private var instructions: String
    @State private var lines: [LooseLine]
    @State private var editingLine: LooseLine?
    @State private var addingLine = false
    @State private var isSaving = false
    @State private var errorMessage: String?
    @State private var pickedPhoto: PhotosPickerItem?
    @State private var photoToCrop: PhotoSelection?
    @State private var selectedPhoto: CGImage?
    @State private var removeUploadedPhoto = false

    private struct PhotoSelection: Identifiable {
        let id = UUID()
        let image: CGImage
    }

    init(recipe: Recipe, onSaved: @escaping (Recipe) -> Void) {
        self.onSaved = onSaved
        _savedRecipe = State(initialValue: recipe)
        _title = State(initialValue: recipe.title)
        _servings = State(initialValue: recipe.servings.map(String.init) ?? "")
        _prepMinutes = State(initialValue: recipe.prepMinutes.map(String.init) ?? "")
        _cookMinutes = State(initialValue: recipe.cookMinutes.map(String.init) ?? "")
        _tags = State(initialValue: recipe.tags.joined(separator: ", "))
        _imageUrl = State(initialValue: recipe.imageUploaded == true ? "" : recipe.imageUrl ?? "")
        _instructions = State(initialValue: recipe.instructions ?? "")
        _lines = State(
            initialValue: recipe.ingredients.map(\.editable)
        )
    }

    /// The original lines, in the shape the editor holds them, so "did an
    /// ingredient actually change?" is a straight comparison.
    private var originalLines: [(String, Double?, String?)] {
        savedRecipe.ingredients.map(\.editable).map { ($0.name, $0.quantity, $0.unit) }
    }

    private var ingredientsChanged: Bool {
        lines.map { ($0.name, $0.quantity, $0.unit) }.elementsEqual(originalLines) { left, right in
            left.0 == right.0 && left.1 == right.1 && left.2 == right.2
        } == false
    }

    private var trimmedImageUrl: String { imageUrl.trimmingCharacters(in: .whitespacesAndNewlines) }

    /// The field is fine empty (no photo); anything else has to be a URL the
    /// app will actually load, so a typo is caught here rather than showing as
    /// a permanently blank image.
    private var imageUrlIsUsable: Bool { RecipeImageURL.parse(trimmedImageUrl) != nil }
    private var isLoadingPhoto: Bool { pickedPhoto != nil }

    private var canSave: Bool {
        !isLoadingPhoto && !title.trimmingCharacters(in: .whitespaces).isEmpty
            && (selectedPhoto != nil || trimmedImageUrl.isEmpty || imageUrlIsUsable)
    }

    var body: some View {
        Form {
            Section("Recipe") {
                TextField("Title", text: $title)
                LabeledContent("Servings") {
                    TextField("unknown", text: $servings)
                        .keyboardType(.numberPad)
                        .multilineTextAlignment(.trailing)
                }
                LabeledContent("Prep (min)") {
                    TextField("—", text: $prepMinutes)
                        .keyboardType(.numberPad)
                        .multilineTextAlignment(.trailing)
                }
                LabeledContent("Cook (min)") {
                    TextField("—", text: $cookMinutes)
                        .keyboardType(.numberPad)
                        .multilineTextAlignment(.trailing)
                }
                TextField("Tags, comma separated", text: $tags)
                    .textInputAutocapitalization(.never)
            }

            photoSection

            Section {
                ForEach(lines) { line in
                    EditableLineRow(
                        line: line,
                        onEdit: { editingLine = line },
                        onDelete: { lines.removeAll { $0.id == line.id } }
                    )
                }
                .onMove { lines.move(fromOffsets: $0, toOffset: $1) }
                Button {
                    addingLine = true
                } label: {
                    Label("Add an ingredient", systemImage: "plus.circle")
                }
            } header: {
                Text("Ingredients")
            } footer: {
                if ingredientsChanged {
                    Text("Changing ingredients updates the shopping list for every meal using this recipe. Things you've already ticked off stay ticked.")
                }
            }

            Section("Method") {
                TextField("Instructions", text: $instructions, axis: .vertical)
                    .lineLimit(6...30)
            }

            if let errorMessage {
                Section {
                    Text(errorMessage).foregroundStyle(.red).font(.callout)
                }
            }

            Section {
                Button(action: save) {
                    if isSaving {
                        ProgressView().frame(maxWidth: .infinity)
                    } else {
                        Text("Save changes").frame(maxWidth: .infinity).fontWeight(.semibold)
                    }
                }
                .disabled(isSaving || !canSave)
            } footer: {
                Text("Saved corrections are kept: re-ingesting the source URL won't overwrite them.")
            }
        }
        .disabled(isSaving)
        .interactiveDismissDisabled(isSaving)
        .navigationTitle("Edit recipe")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) {
                Button("Cancel") { dismiss() }
                    .disabled(isSaving)
            }
            ToolbarItem(placement: .confirmationAction) {
                Button("Save") { save() }
                    .disabled(isSaving || !canSave)
                    .fontWeight(.semibold)
            }
        }
        .task(id: pickedPhoto) {
            guard let pickedPhoto else { return }
            await loadPhoto(pickedPhoto)
        }
        .sheet(item: $photoToCrop) { selection in
            RecipePhotoCropView(image: selection.image) {
                selectedPhoto = $0
            }
        }
        .sheet(item: $editingLine) { line in
            NavigationStack {
                IngredientLineEditor(line: line, title: "Edit ingredient") { updated in
                    guard let index = lines.firstIndex(where: { $0.id == line.id }) else { return }
                    lines[index] = updated
                }
            }
        }
        .sheet(isPresented: $addingLine) {
            NavigationStack {
                IngredientLineEditor(line: nil, title: "Add ingredient") { lines.append($0) }
            }
        }
    }

    private var photoSection: some View {
        Section("Photo") {
            if let preview = selectedPhoto {
                HStack(spacing: 12) {
                    Image(decorative: preview, scale: 1)
                        .resizable()
                        .scaledToFit()
                        .clipShape(.rect(cornerRadius: 8))
                        .frame(maxWidth: 144, maxHeight: 112)
                    Text("Preview")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                Button("Discard Selected Photo") { selectedPhoto = nil }
            } else {
                TextField(savedRecipe.imageUploaded == true ? "Replace with image URL" : "https://…",
                          text: $imageUrl, axis: .vertical)
                    .keyboardType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .lineLimit(1...3)

                if !trimmedImageUrl.isEmpty {
                    photoPreview(trimmedImageUrl, valid: imageUrlIsUsable)
                    Button("Clear Image URL") { imageUrl = "" }
                } else if removeUploadedPhoto {
                    Button("Undo Remove Photo") { removeUploadedPhoto = false }
                } else if savedRecipe.imageUploaded == true {
                    photoPreview(savedRecipe.imageUrl, valid: true)
                    Button("Remove Photo", role: .destructive) { removeUploadedPhoto = true }
                }
            }

            if session.recipePhotoMaxBytes != nil {
                PhotosPicker(selection: $pickedPhoto, matching: .images, preferredItemEncoding: .current) {
                    Label("Choose from Photos", systemImage: "photo")
                }
                .disabled(isLoadingPhoto)
            }
            if isLoadingPhoto { ProgressView("Loading photo…") }
        }
    }

    private func photoPreview(_ url: String?, valid: Bool) -> some View {
        HStack(spacing: 12) {
            RecipeThumbnail(imageUrl: url, size: 64)
            Text(valid ? "Preview" : "Needs to start with http:// or https://")
                .font(.footnote)
                .foregroundStyle(valid ? Color.secondary : Color.red)
        }
    }

    private func loadPhoto(_ item: PhotosPickerItem) async {
        errorMessage = nil
        defer { pickedPhoto = nil }
        do {
            guard let data = try await item.loadTransferable(type: Data.self) else {
                throw RecipePhoto.Failure.unreadable
            }
            let image = try await Task.detached { try RecipePhoto.open(data) }.value
            try Task.checkCancellation()
            photoToCrop = PhotoSelection(image: image)
        } catch is CancellationError {
            return
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    private func save() {
        guard !isSaving, canSave else { return }
        isSaving = true
        errorMessage = nil
        Task {
            defer { isSaving = false }
            var fieldsSaved = false
            do {
                var jpeg: Data?
                if let selectedPhoto {
                    guard let maxBytes = session.recipePhotoMaxBytes else {
                        errorMessage = "Photo uploads are unavailable on this server."
                        return
                    }
                    jpeg = try await Task.detached { try RecipePhoto.jpeg(selectedPhoto, maxBytes: maxBytes) }.value
                }

                fieldsSaved = try await saveFields()
                if let jpeg {
                    onSaved(try await store.uploadPhoto(id: savedRecipe.id, jpeg: jpeg))
                } else if removeUploadedPhoto && trimmedImageUrl.isEmpty {
                    onSaved(try await store.removePhoto(id: savedRecipe.id))
                }
                dismiss()
            } catch {
                // Unit rejections carry the exact conversion ("2 tbsp → 30 ml")
                // — far more use than "couldn't save".
                errorMessage = fieldsSaved
                    ? "Recipe changes were saved. The photo change failed. \(error.localizedDescription)"
                    : error.localizedDescription
            }
        }
    }

    private func saveFields() async throws -> Bool {
        // The outer optional distinguishes an untouched field from an explicit clear.
        func change<Value: Equatable>(_ value: Value, from saved: Value) -> Value? {
            value == saved ? nil : .some(value)
        }

        let titleChange = change(title.trimmingCharacters(in: .whitespaces),
                                 from: savedRecipe.title.trimmingCharacters(in: .whitespaces))
        let servingsChange = change(Int(servings), from: savedRecipe.servings)
        let prepChange = change(Int(prepMinutes), from: savedRecipe.prepMinutes)
        let cookChange = change(Int(cookMinutes), from: savedRecipe.cookMinutes)
        let instructionsChange: String?? = change(instructions, from: savedRecipe.instructions ?? "")
            .map { $0.isEmpty ? nil : $0 }
        let tagsChange = change(tags, from: savedRecipe.tags.joined(separator: ", ")).map { draft in
            draft.split(separator: ",")
                .map { $0.trimmingCharacters(in: .whitespaces).lowercased() }
                .filter { !$0.isEmpty }
        }
        let oldLink = savedRecipe.imageUploaded == true ? "" : (savedRecipe.imageUrl ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let linkChange: String?? = selectedPhoto == nil
            ? change(trimmedImageUrl, from: oldLink).map { $0.isEmpty ? nil : $0 }
            : nil
        let ingredientChange = ingredientsChanged ? lines : nil

        guard titleChange != nil || servingsChange != nil || prepChange != nil || cookChange != nil
            || instructionsChange != nil || tagsChange != nil || linkChange != nil || ingredientChange != nil
        else { return false }

        let updated = try await store.update(
            id: savedRecipe.id,
            title: titleChange, servings: servingsChange, prepMinutes: prepChange, cookMinutes: cookChange,
            imageUrl: linkChange, instructions: instructionsChange, tags: tagsChange, ingredients: ingredientChange
        )
        savedRecipe = updated
        onSaved(updated)
        // The server can normalize these. A photo retry should keep the saved values.
        if tagsChange != nil { tags = updated.tags.joined(separator: ", ") }
        if ingredientChange != nil {
            lines = updated.ingredients.map(\.editable)
            await listStore.sync()
        }
        return true
    }
}
